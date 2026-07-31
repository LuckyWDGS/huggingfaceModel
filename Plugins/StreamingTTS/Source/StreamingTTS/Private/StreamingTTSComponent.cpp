#include "StreamingTTSComponent.h"

#include "Async/Async.h"
#include "Dom/JsonObject.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "IWebSocket.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "StreamingTTSProtocol.h"
#include "TTSAudioPlaybackComponent.h"
#include "TimerManager.h"
#include "WebSocketsModule.h"

namespace
{
	bool TryReadId(const TSharedPtr<FJsonObject>& Object, const TCHAR* Field, uint64& OutId)
	{
		FString Value;
		if (!Object.IsValid() || !Object->TryGetStringField(Field, Value) || Value.IsEmpty())
		{
			return false;
		}
		uint64 Result = 0;
		for (const TCHAR Character : Value)
		{
			if (Character < TEXT('0') || Character > TEXT('9')) return false;
			const uint64 Digit = Character - TEXT('0');
			if (Result > (MAX_uint64 - Digit) / 10) return false;
			Result = Result * 10 + Digit;
		}
		OutId = Result;
		return true;
	}

	FString IdString(const uint64 Id) { return FString::Printf(TEXT("%llu"), static_cast<unsigned long long>(Id)); }
	FString IdString(const uint32 Id) { return FString::Printf(TEXT("%u"), Id); }
	int32 CountUnicodeScalars(const FString& Text)
	{
		int32 Count = 0;
		for (int32 Index = 0; Index < Text.Len(); ++Index, ++Count)
		{
			if (StringConv::IsHighSurrogate(Text[Index]) && Index + 1 < Text.Len() && StringConv::IsLowSurrogate(Text[Index + 1])) ++Index;
		}
		return Count;
	}
}

UStreamingTTSComponent::UStreamingTTSComponent()
{
	PrimaryComponentTick.bCanEverTick = false;
}

void UStreamingTTSComponent::BeginPlay()
{
	Super::BeginPlay();
	CreatePlaybackComponent();
}

void UStreamingTTSComponent::CreatePlaybackComponent()
{
	if (PlaybackComponent != nullptr)
	{
		return;
	}
	if (AActor* Owner = GetOwner())
	{
		PlaybackComponent = Owner->FindComponentByClass<UTTSAudioPlaybackComponent>();
		if (PlaybackComponent == nullptr)
		{
			PlaybackComponent = NewObject<UTTSAudioPlaybackComponent>(Owner, TEXT("StreamingTTSPlayback"));
			PlaybackComponent->RegisterComponent();
		}
	}
	else
	{
		PlaybackComponent = NewObject<UTTSAudioPlaybackComponent>(this);
	}
	PlaybackComponent->OnPlaybackStarted.AddDynamic(this, &UStreamingTTSComponent::HandlePlaybackStarted);
	PlaybackComponent->OnPlaybackDrained.AddDynamic(this, &UStreamingTTSComponent::HandlePlaybackDrained);
}

void UStreamingTTSComponent::Connect()
{
	if (ConnectionState != EStreamingTTSConnectionState::Disconnected || ServiceUrl.TrimStartAndEnd().IsEmpty())
	{
		return;
	}
	bManualDisconnect = false;
	if (GetWorld() != nullptr) GetWorld()->GetTimerManager().ClearTimer(ReconnectTimer);
	if (GetWorld() != nullptr) GetWorld()->GetTimerManager().ClearTimer(SegmentRetryTimer);
	SetConnectionState(EStreamingTTSConnectionState::Connecting);
	FWebSocketsModule& Module = FModuleManager::LoadModuleChecked<FWebSocketsModule>(TEXT("WebSockets"));
	Socket = Module.CreateWebSocket(ServiceUrl.TrimStartAndEnd());
	BindSocketCallbacks();
	Socket->Connect();
}

void UStreamingTTSComponent::BindSocketCallbacks()
{
	Socket->OnConnected().AddUObject(this, &UStreamingTTSComponent::HandleSocketConnected);
	Socket->OnConnectionError().AddUObject(this, &UStreamingTTSComponent::HandleSocketConnectionError);
	Socket->OnClosed().AddUObject(this, &UStreamingTTSComponent::HandleSocketClosed);
	Socket->OnMessage().AddUObject(this, &UStreamingTTSComponent::HandleSocketMessage);
	Socket->OnBinaryMessage().AddUObject(this, &UStreamingTTSComponent::HandleSocketBinaryMessage);
}

void UStreamingTTSComponent::Disconnect()
{
	bManualDisconnect = true;
	if (GetWorld() != nullptr) GetWorld()->GetTimerManager().ClearTimer(ReconnectTimer);
	if (GetWorld() != nullptr) GetWorld()->GetTimerManager().ClearTimer(SegmentRetryTimer);
	CancelSpeechTurn();
	if (Socket.IsValid())
	{
		Socket->OnConnected().RemoveAll(this);
		Socket->OnConnectionError().RemoveAll(this);
		Socket->OnClosed().RemoveAll(this);
		Socket->OnMessage().RemoveAll(this);
		Socket->OnBinaryMessage().RemoveAll(this);
		Socket->Close(1000, TEXT("UE client disconnect"));
		Socket.Reset();
	}
	CancellingGenerationId = 0;
	bStartPendingForCancellation = false;
	SetConnectionState(EStreamingTTSConnectionState::Disconnected);
}

void UStreamingTTSComponent::HandleSocketConnected()
{
	if (!IsInGameThread())
	{
		TWeakObjectPtr<UStreamingTTSComponent> WeakThis(this);
		AsyncTask(ENamedThreads::GameThread, [WeakThis]() { if (WeakThis.IsValid()) WeakThis->HandleSocketConnected(); });
		return;
	}
	SetConnectionState(EStreamingTTSConnectionState::Negotiating);
	SendHello();
}

void UStreamingTTSComponent::SendHello()
{
	const TSharedRef<FJsonObject> Message = MakeShared<FJsonObject>();
	Message->SetStringField(TEXT("type"), TEXT("hello"));
	Message->SetNumberField(TEXT("protocol_version"), 1);
	Message->SetStringField(TEXT("client_id"), ClientId);
	SendJson(Message);
}

bool UStreamingTTSComponent::SendJson(const TSharedRef<FJsonObject>& Object)
{
	if (!Socket.IsValid() || !Socket->IsConnected())
	{
		return false;
	}
	FString Serialized;
	const TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&Serialized);
	if (!FJsonSerializer::Serialize(Object, Writer))
	{
		return false;
	}
	Socket->Send(Serialized);
	return true;
}

int64 UStreamingTTSComponent::BeginSpeechTurn(const FString& VoiceId, const FString& Language)
{
	if (ConnectionState != EStreamingTTSConnectionState::Ready)
	{
		ReportError(TEXT("TTS 服务尚未完成连接和协议协商。"));
		return -1;
	}
	if (bTurnActive)
	{
		CancelSpeechTurn();
	}
	if (LastGenerationId >= static_cast<uint64>(MAX_int64))
	{
		ReportError(TEXT("TTS generation_id 已耗尽；请重新连接以建立新的连接身份。"));
		Disconnect();
		return -1;
	}
	ActiveGenerationId = ++LastGenerationId;
	bTurnActive = true;
	bTurnStartedAck = false;
	NextSegmentToSubmit = 0;
	ExpectedAudioSegment = 0;
	ExpectedAudioChunk = 0;
	bFinishRequested = false;
	bFinishSent = false;
	bRemoteTurnCompleted = false;
	bSpeechStartedForTurn = false;
	bBackpressured = false;
	ServerWindowRemaining = 8;
	PendingTextSegments.Reset();
	PendingVoiceId = VoiceId.TrimStartAndEnd();
	PendingLanguage = Language.TrimStartAndEnd().IsEmpty() ? TEXT("Chinese") : Language.TrimStartAndEnd();
	bStartPendingForCancellation = CancellingGenerationId != 0;
	PendingRawFrame.Reset();
	ResetAudioPlayback();
	if (bStartPendingForCancellation)
	{
		return static_cast<int64>(ActiveGenerationId);
	}
	return SendTurnStart() ? static_cast<int64>(ActiveGenerationId) : -1;
}

bool UStreamingTTSComponent::SendTurnStart()
{
	const TSharedRef<FJsonObject> Message = MakeShared<FJsonObject>();
	Message->SetStringField(TEXT("type"), TEXT("turn.start"));
	Message->SetStringField(TEXT("generation_id"), IdString(ActiveGenerationId));
	Message->SetStringField(TEXT("voice_id"), PendingVoiceId);
	Message->SetStringField(TEXT("language"), PendingLanguage);
	Message->SetStringField(TEXT("input_mode"), TEXT("segments"));
	if (!SendJson(Message))
	{
		ReportError(TEXT("无法发送 TTS turn.start。"));
		ResetTurnState(false);
		return false;
	}
	bStartPendingForCancellation = false;
	return true;
}

bool UStreamingTTSComponent::QueueTextSegment(const FString& Text)
{
	const FString Trimmed = Text.TrimStartAndEnd();
	FTCHARToUTF8 Utf8(*Trimmed);
	if (!bTurnActive || bFinishRequested || Trimmed.IsEmpty() || CountUnicodeScalars(Trimmed) > ServerMaxSegmentCodepoints || Utf8.Length() > ServerMaxSegmentUtf8Bytes)
	{
		ReportError(TEXT("TTS 文本段为空、超过 512 字符，或当前轮次不可接收文本。"));
		return false;
	}
	FPendingTextSegment& Pending = PendingTextSegments.AddDefaulted_GetRef();
	Pending.SegmentId = NextSegmentToSubmit++;
	Pending.Text = Trimmed;
	PumpPendingSegments();
	return true;
}

void UStreamingTTSComponent::PumpPendingSegments()
{
	if (!bTurnActive || !bTurnStartedAck || bBackpressured || ServerWindowRemaining <= 0) return;
	for (FPendingTextSegment& Pending : PendingTextSegments)
	{
		if (Pending.bSent) continue;
		const TSharedRef<FJsonObject> Message = MakeShared<FJsonObject>();
		Message->SetStringField(TEXT("type"), TEXT("segment.commit"));
		Message->SetStringField(TEXT("generation_id"), IdString(ActiveGenerationId));
		Message->SetStringField(TEXT("segment_id"), IdString(Pending.SegmentId));
		Message->SetStringField(TEXT("text"), Pending.Text);
		if (!SendJson(Message)) return;
		Pending.bSent = true;
		--ServerWindowRemaining;
		break; // One unacknowledged commit at a time preserves retry ordering.
	}
}

void UStreamingTTSComponent::RetryBackpressuredSegment()
{
	bBackpressured = false;
	ServerWindowRemaining = FMath::Max(ServerWindowRemaining, 1);
	PumpPendingSegments();
}

void UStreamingTTSComponent::ScheduleSegmentRetry(const double RetryAfterMs)
{
	if (GetWorld() == nullptr) return;
	GetWorld()->GetTimerManager().SetTimer(
		SegmentRetryTimer,
		this,
		&UStreamingTTSComponent::RetryBackpressuredSegment,
		FMath::Clamp(static_cast<float>(RetryAfterMs / 1000.0), 0.05f, 5.0f),
		false);
}

bool UStreamingTTSComponent::FinishSpeechTurn()
{
	if (!bTurnActive || bFinishRequested)
	{
		return false;
	}
	bFinishRequested = true;
	TrySendFinish();
	return true;
}

void UStreamingTTSComponent::TrySendFinish()
{
	if (!bTurnActive || !bFinishRequested || bFinishSent || !bTurnStartedAck || !PendingTextSegments.IsEmpty()) return;
	const TSharedRef<FJsonObject> Message = MakeShared<FJsonObject>();
	Message->SetStringField(TEXT("type"), TEXT("turn.finish"));
	Message->SetStringField(TEXT("generation_id"), IdString(ActiveGenerationId));
	if (!SendJson(Message))
	{
		ReportError(TEXT("无法发送 TTS turn.finish。"));
		return;
	}
	bFinishSent = true;
}

void UStreamingTTSComponent::CancelSpeechTurn()
{
	if (bTurnActive)
	{
		CancellingGenerationId = ActiveGenerationId;
		const TSharedRef<FJsonObject> Message = MakeShared<FJsonObject>();
		Message->SetStringField(TEXT("type"), TEXT("turn.cancel"));
		Message->SetStringField(TEXT("generation_id"), IdString(ActiveGenerationId));
		SendJson(Message);
	}
	ResetTurnState(true);
}

void UStreamingTTSComponent::ResetAudioPlayback()
{
	CreatePlaybackComponent();
	PlaybackComponent->ResetPlayback();
}

void UStreamingTTSComponent::ResetTurnState(const bool bResetPlayback)
{
	bTurnActive = false;
	bTurnStartedAck = false;
	bFinishRequested = false;
	bFinishSent = false;
	bRemoteTurnCompleted = false;
	bSpeechStartedForTurn = false;
	NextSegmentToSubmit = 0;
	ExpectedAudioSegment = 0;
	ExpectedAudioChunk = 0;
	PendingTextSegments.Reset();
	PendingRawFrame.Reset();
	if (bResetPlayback) ResetAudioPlayback();
}

void UStreamingTTSComponent::HandleSocketMessage(const FString& Message)
{
	if (!IsInGameThread())
	{
		const FString Copy = Message;
		TWeakObjectPtr<UStreamingTTSComponent> WeakThis(this);
		AsyncTask(ENamedThreads::GameThread, [WeakThis, Copy]() { if (WeakThis.IsValid()) WeakThis->HandleSocketMessage(Copy); });
		return;
	}
	HandleControlMessage(Message);
}

void UStreamingTTSComponent::HandleControlMessage(const FString& Message)
{
	TSharedPtr<FJsonObject> Object;
	const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(Message);
	if (!FJsonSerializer::Deserialize(Reader, Object) || !Object.IsValid())
	{
		ReportError(TEXT("收到无效的 TTS JSON 控制消息。"));
		return;
	}
	FString Type;
	if (!Object->TryGetStringField(TEXT("type"), Type))
	{
		ReportError(TEXT("TTS 控制消息缺少 type。"));
		return;
	}
	if (Type == TEXT("session.ready"))
	{
		double Version = 0.0;
		const TSharedPtr<FJsonObject>* Audio = nullptr;
		const TSharedPtr<FJsonObject>* Limits = nullptr;
		double SampleRate = 0.0, Channels = 0.0, Bits = 0.0, MaxPayload = 0.0, MaxPending = 0.0, MaxCodepoints = 0.0, MaxUtf8Bytes = 0.0;
		FString Format;
		const bool bValid = Object->TryGetNumberField(TEXT("protocol_version"), Version) && Version == 1.0
			&& Object->TryGetObjectField(TEXT("audio"), Audio) && Audio != nullptr && Audio->IsValid()
			&& (*Audio)->TryGetStringField(TEXT("format"), Format) && Format == TEXT("pcm_s16le")
			&& (*Audio)->TryGetNumberField(TEXT("sample_rate"), SampleRate) && SampleRate == 24000.0
			&& (*Audio)->TryGetNumberField(TEXT("channels"), Channels) && Channels == 1.0
			&& (*Audio)->TryGetNumberField(TEXT("bits_per_sample"), Bits) && Bits == 16.0
			&& Object->TryGetObjectField(TEXT("limits"), Limits) && Limits != nullptr && Limits->IsValid()
			&& (*Limits)->TryGetNumberField(TEXT("max_audio_payload_bytes"), MaxPayload) && MaxPayload > 0.0 && MaxPayload <= StreamingTTSProtocol::MaxPayloadBytes
			&& (*Limits)->TryGetNumberField(TEXT("max_pending_segments"), MaxPending) && MaxPending > 0.0 && MaxPending <= 8.0
			&& (*Limits)->TryGetNumberField(TEXT("max_segment_codepoints"), MaxCodepoints) && MaxCodepoints > 0.0 && MaxCodepoints <= 512.0
			&& (*Limits)->TryGetNumberField(TEXT("max_segment_utf8_bytes"), MaxUtf8Bytes) && MaxUtf8Bytes > 0.0 && MaxUtf8Bytes <= 2048.0;
		if (!bValid)
		{
			ReportError(TEXT("TTS session.ready 协议、音频格式或安全上限不兼容。"));
			Disconnect();
			return;
		}
		ServerWindowRemaining = static_cast<int32>(MaxPending);
		ServerMaxSegmentCodepoints = static_cast<int32>(MaxCodepoints);
		ServerMaxSegmentUtf8Bytes = static_cast<int32>(MaxUtf8Bytes);
		SetConnectionState(EStreamingTTSConnectionState::Ready);
		return;
	}
	if (Type == TEXT("pong"))
	{
		return;
	}
	if (Type == TEXT("error"))
	{
		uint64 ScopedGeneration = 0;
		if (Object->HasField(TEXT("generation_id")) && (!TryReadId(Object, TEXT("generation_id"), ScopedGeneration) || ScopedGeneration != ActiveGenerationId)) return;
		FString ErrorMessage;
		Object->TryGetStringField(TEXT("message"), ErrorMessage);
		ReportError(ErrorMessage.IsEmpty() ? TEXT("TTS 服务拒绝了请求。") : ErrorMessage);
		if (bTurnActive && !bTurnStartedAck) ResetTurnState(true);
		return;
	}
	uint64 GenerationId = 0;
	if (Type == TEXT("turn.started") && TryReadId(Object, TEXT("generation_id"), GenerationId) && bTurnActive && GenerationId == ActiveGenerationId)
	{
		bTurnStartedAck = true;
		PumpPendingSegments();
		TrySendFinish();
		return;
	}
	if (Type == TEXT("backpressure") && TryReadId(Object, TEXT("generation_id"), GenerationId) && GenerationId == ActiveGenerationId)
	{
		double Window = 0.0;
		Object->TryGetNumberField(TEXT("window_remaining"), Window);
		ServerWindowRemaining = FMath::Max(0, static_cast<int32>(Window));
		bBackpressured = ServerWindowRemaining == 0;
		if (bBackpressured)
		{
			for (FPendingTextSegment& Pending : PendingTextSegments)
			{
				if (Pending.bSent)
				{
					Pending.bSent = false;
					break;
				}
			}
			double RetryAfterMs = 250.0;
			Object->TryGetNumberField(TEXT("retry_after_ms"), RetryAfterMs);
			ScheduleSegmentRetry(RetryAfterMs);
		}
		else
		{
			if (GetWorld() != nullptr) GetWorld()->GetTimerManager().ClearTimer(SegmentRetryTimer);
			PumpPendingSegments();
		}
		return;
	}
	if (Type == TEXT("segment.accepted"))
	{
		uint64 SegmentId = 0;
		if (TryReadId(Object, TEXT("generation_id"), GenerationId) && TryReadId(Object, TEXT("segment_id"), SegmentId) && GenerationId == ActiveGenerationId && SegmentId <= MAX_uint32)
		{
			PendingTextSegments.RemoveAll([SegmentId](const FPendingTextSegment& Pending) { return Pending.SegmentId == SegmentId; });
			double Window = 0.0;
			if (Object->TryGetNumberField(TEXT("window_remaining"), Window)) ServerWindowRemaining = FMath::Max(0, static_cast<int32>(Window));
			OnSegmentAccepted.Broadcast(static_cast<int64>(GenerationId), static_cast<int32>(SegmentId));
			PumpPendingSegments();
			TrySendFinish();
		}
		return;
	}
	if (Type == TEXT("segment.rejected"))
	{
		uint64 SegmentId = 0;
		bool bRetryable = false;
		Object->TryGetBoolField(TEXT("retryable"), bRetryable);
		const bool bMatchesActive = TryReadId(Object, TEXT("generation_id"), GenerationId) && TryReadId(Object, TEXT("segment_id"), SegmentId) && GenerationId == ActiveGenerationId;
		if (bMatchesActive)
		{
			for (FPendingTextSegment& Pending : PendingTextSegments) if (Pending.SegmentId == SegmentId) Pending.bSent = false;
			bBackpressured = bRetryable;
			if (bRetryable && GetWorld() != nullptr)
			{
				double RetryAfterMs = 250.0;
				Object->TryGetNumberField(TEXT("retry_after_ms"), RetryAfterMs);
				ScheduleSegmentRetry(RetryAfterMs);
			}
		}
		FString ErrorMessage;
		Object->TryGetStringField(TEXT("message"), ErrorMessage);
		if (bMatchesActive)
		{
			ReportError(ErrorMessage.IsEmpty() ? TEXT("TTS 服务拒绝了文本段。") : ErrorMessage);
			if (!bRetryable) CancelSpeechTurn();
		}
		return;
	}
	if (Type == TEXT("segment.completed"))
	{
		if (TryReadId(Object, TEXT("generation_id"), GenerationId) && GenerationId == ActiveGenerationId)
		{
			double Window = 0.0;
			if (Object->TryGetNumberField(TEXT("window_remaining"), Window) && Window > 0)
			{
				bBackpressured = false;
				ServerWindowRemaining = static_cast<int32>(Window);
				PumpPendingSegments();
			}
			TrySendFinish();
		}
		return;
	}
	if (Type == TEXT("turn.completed") && TryReadId(Object, TEXT("generation_id"), GenerationId) && bTurnActive && GenerationId == ActiveGenerationId)
	{
		if (ExpectedAudioChunk != 0 || ExpectedAudioSegment != NextSegmentToSubmit)
		{
			HandleTurnTerminal(GenerationId, false, TEXT("TTS turn.completed 到达时音频段尚未完整结束。"));
			return;
		}
		bRemoteTurnCompleted = true;
		CheckLocalCompletion();
		return;
	}
	if (Type == TEXT("turn.cancelled") && TryReadId(Object, TEXT("generation_id"), GenerationId) && GenerationId == CancellingGenerationId)
	{
		CancellingGenerationId = 0;
		if (bTurnActive && bStartPendingForCancellation) SendTurnStart();
		return;
	}
	if ((Type == TEXT("turn.failed") || Type == TEXT("segment.failed")) && TryReadId(Object, TEXT("generation_id"), GenerationId) && GenerationId == ActiveGenerationId)
	{
		FString ErrorMessage;
		Object->TryGetStringField(TEXT("message"), ErrorMessage);
		HandleTurnTerminal(GenerationId, false, ErrorMessage.IsEmpty() ? TEXT("TTS 合成失败。") : ErrorMessage);
	}
}

void UStreamingTTSComponent::HandleSocketBinaryMessage(const void* Data, const SIZE_T Size, const bool bIsLastFragment)
{
	if (!IsInGameThread())
	{
		TArray<uint8> Copy;
		Copy.Append(static_cast<const uint8*>(Data), static_cast<int32>(Size));
		TWeakObjectPtr<UStreamingTTSComponent> WeakThis(this);
		AsyncTask(ENamedThreads::GameThread, [WeakThis, Copy = MoveTemp(Copy), bIsLastFragment]() { if (WeakThis.IsValid()) WeakThis->HandleSocketBinaryMessage(Copy.GetData(), Copy.Num(), bIsLastFragment); });
		return;
	}
	if (Size > static_cast<SIZE_T>(StreamingTTSProtocol::HeaderSize + StreamingTTSProtocol::MaxPayloadBytes) || PendingRawFrame.Num() + Size > static_cast<SIZE_T>(StreamingTTSProtocol::HeaderSize + StreamingTTSProtocol::MaxPayloadBytes))
	{
		PendingRawFrame.Reset();
		ReportError(TEXT("TTS 二进制消息超过接收安全上限。"));
		return;
	}
	PendingRawFrame.Append(static_cast<const uint8*>(Data), static_cast<int32>(Size));
	if (!bIsLastFragment)
	{
		return;
	}
	FString Error;
	ConsumeBinaryFrame(PendingRawFrame, Error);
	PendingRawFrame.Reset();
	if (!Error.IsEmpty()) ReportError(Error);
}

bool UStreamingTTSComponent::ConsumeBinaryFrame(const TConstArrayView<uint8> Bytes, FString& OutError)
{
	FStreamingTTSAudioFrame Frame;
	if (!FStreamingTTSProtocol::ParseAudioFrame(Bytes.GetData(), Bytes.Num(), Frame, OutError))
	{
		return false;
	}
	if (!bTurnActive || Frame.GenerationId != ActiveGenerationId)
	{
		OutError.Reset();
		return false;
	}
	if (Frame.SegmentId != ExpectedAudioSegment || Frame.ChunkId != ExpectedAudioChunk)
	{
		OutError = TEXT("TTS 音频 segment/chunk 顺序不连续。帧已丢弃。");
		return false;
	}
	if ((ExpectedAudioChunk == 0 && !Frame.IsBegin()) || (ExpectedAudioChunk != 0 && Frame.IsBegin()))
	{
		OutError = TEXT("TTS 音频 begin 标记与 chunk 顺序不一致。帧已丢弃。");
		return false;
	}
	CreatePlaybackComponent();
	if (!Frame.PcmBytes.IsEmpty() && !PlaybackComponent->QueuePcm16(Frame.PcmBytes))
	{
		OutError = TEXT("无法将 PCM16 数据加入 Unreal 播放队列。");
		return false;
	}
	if (Frame.IsEnd())
	{
		++ExpectedAudioSegment;
		ExpectedAudioChunk = 0;
	}
	else
	{
		++ExpectedAudioChunk;
	}
	OutError.Reset();
	return true;
}

void UStreamingTTSComponent::HandlePlaybackStarted()
{
	if (bTurnActive && !bSpeechStartedForTurn)
	{
		bSpeechStartedForTurn = true;
		OnSpeechStarted.Broadcast(static_cast<int64>(ActiveGenerationId));
	}
}

void UStreamingTTSComponent::HandlePlaybackDrained()
{
	CheckLocalCompletion();
}

void UStreamingTTSComponent::CheckLocalCompletion()
{
	if (bTurnActive && bRemoteTurnCompleted && PlaybackComponent != nullptr && PlaybackComponent->GetQueuedAudioBytes() == 0)
	{
		const uint64 CompletedGeneration = ActiveGenerationId;
		ResetTurnState(false);
		OnSpeechCompleted.Broadcast(static_cast<int64>(CompletedGeneration));
	}
}

void UStreamingTTSComponent::HandleTurnTerminal(const uint64 GenerationId, const bool bCancelled, const FString& FailureMessage)
{
	if (!bTurnActive || GenerationId != ActiveGenerationId) return;
	ResetTurnState(true);
	CancellingGenerationId = 0;
	bStartPendingForCancellation = false;
	if (!bCancelled && !FailureMessage.IsEmpty()) ReportError(FailureMessage);
}

void UStreamingTTSComponent::HandleSocketConnectionError(const FString& Error)
{
	if (!IsInGameThread())
	{
		const FString Copy = Error;
		TWeakObjectPtr<UStreamingTTSComponent> WeakThis(this);
		AsyncTask(ENamedThreads::GameThread, [WeakThis, Copy]() { if (WeakThis.IsValid()) WeakThis->HandleSocketConnectionError(Copy); });
		return;
	}
	Socket.Reset();
	SetConnectionState(EStreamingTTSConnectionState::Disconnected);
	ResetTurnState(true);
	CancellingGenerationId = 0;
	bStartPendingForCancellation = false;
	ReportError(FString::Printf(TEXT("TTS WebSocket 连接失败：%s"), *Error));
	ScheduleReconnect();
}

void UStreamingTTSComponent::HandleSocketClosed(const int32 StatusCode, const FString& Reason, const bool bWasClean)
{
	if (!IsInGameThread())
	{
		const FString Copy = Reason;
		TWeakObjectPtr<UStreamingTTSComponent> WeakThis(this);
		AsyncTask(ENamedThreads::GameThread, [WeakThis, StatusCode, Copy, bWasClean]() { if (WeakThis.IsValid()) WeakThis->HandleSocketClosed(StatusCode, Copy, bWasClean); });
		return;
	}
	Socket.Reset();
	SetConnectionState(EStreamingTTSConnectionState::Disconnected);
	ResetTurnState(true);
	CancellingGenerationId = 0;
	bStartPendingForCancellation = false;
	if (!bWasClean && !bManualDisconnect)
	{
		ReportError(FString::Printf(TEXT("TTS WebSocket 意外关闭（%d）：%s"), StatusCode, *Reason));
	}
	ScheduleReconnect();
}

void UStreamingTTSComponent::ScheduleReconnect()
{
	if (!bAutoReconnect || bManualDisconnect || GetWorld() == nullptr)
	{
		return;
	}
	GetWorld()->GetTimerManager().SetTimer(ReconnectTimer, this, &UStreamingTTSComponent::Connect, ReconnectDelaySeconds, false);
}

void UStreamingTTSComponent::SetConnectionState(const EStreamingTTSConnectionState NewState)
{
	if (ConnectionState != NewState)
	{
		ConnectionState = NewState;
		OnConnectionStateChanged.Broadcast(NewState);
	}
}

void UStreamingTTSComponent::ReportError(const FString& Message)
{
	OnTTSError.Broadcast(Message);
}

#if WITH_DEV_AUTOMATION_TESTS
void UStreamingTTSComponent::TestStartTurn(const uint64 GenerationId)
{
	LastGenerationId = FMath::Max(LastGenerationId, GenerationId);
	ActiveGenerationId = GenerationId;
	bTurnActive = true;
	bTurnStartedAck = true;
	ExpectedAudioSegment = 0;
	ExpectedAudioChunk = 0;
	bRemoteTurnCompleted = false;
	CreatePlaybackComponent();
	ResetAudioPlayback();
}

void UStreamingTTSComponent::TestStartPendingTurn(const uint64 GenerationId)
{
	TestStartTurn(GenerationId);
	bTurnStartedAck = false;
}

bool UStreamingTTSComponent::TestConsumeBinaryFrame(const TConstArrayView<uint8> Bytes, FString& OutError)
{
	return ConsumeBinaryFrame(Bytes, OutError);
}

void UStreamingTTSComponent::TestMarkRemoteCompleted()
{
	bRemoteTurnCompleted = true;
	CheckLocalCompletion();
}
#endif

void UStreamingTTSComponent::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
	bAutoReconnect = false;
	Disconnect();
	Super::EndPlay(EndPlayReason);
}
