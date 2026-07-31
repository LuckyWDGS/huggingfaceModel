#pragma once

#include "Components/ActorComponent.h"
#include "CoreMinimal.h"
#include "StreamingTTSComponent.generated.h"

class IWebSocket;
class UTTSAudioPlaybackComponent;

UENUM(BlueprintType, meta = (DisplayName = "流式 TTS 连接状态", ToolTip = "表示流式 TTS 组件与后端服务之间当前所处的连接阶段。"))
enum class EStreamingTTSConnectionState : uint8
{
	Disconnected UMETA(DisplayName = "未连接", ToolTip = "当前没有可用的 TTS WebSocket 连接。"),
	Connecting UMETA(DisplayName = "正在连接", ToolTip = "正在建立到 TTS 后端的 WebSocket 连接。"),
	Negotiating UMETA(DisplayName = "正在协商协议", ToolTip = "WebSocket 已连接，正在确认协议版本、音频格式和安全上限。"),
	Ready UMETA(DisplayName = "已就绪", ToolTip = "协议协商完成，可以开始提交 TTS 语音轮次。")
};

DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(FStreamingTTSConnectionStateDelegate, EStreamingTTSConnectionState, NewState);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(FStreamingTTSErrorDelegate, const FString&, ErrorMessage);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(FStreamingTTSGenerationDelegate, int64, GenerationId);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_TwoParams(FStreamingTTSSegmentDelegate, int64, GenerationId, int32, SegmentId);

UCLASS(ClassGroup = (TTS), BlueprintType, Blueprintable, meta = (BlueprintSpawnableComponent, DisplayName = "流式 TTS 组件", ToolTip = "连接外部 TTS 服务，提交文本，接收 PCM16 流式音频，并负责顺序校验、背压重试、取消和本地播放。"))
class STREAMINGTTS_API UStreamingTTSComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	UStreamingTTSComponent();

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "TTS|连接", meta = (DisplayName = "TTS WebSocket 地址", ToolTip = "TTS 后端的 WebSocket 流式接口地址。使用本机默认服务时填写 ws://127.0.0.1:8765/v1/tts/stream。"))
	FString ServiceUrl = TEXT("ws://127.0.0.1:8765/v1/tts/stream");

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "TTS|连接", meta = (DisplayName = "客户端 ID", ToolTip = "发送给 TTS 后端的客户端标识，只用于会话区分和日志诊断，不是账号、密钥或声音 ID。"))
	FString ClientId = TEXT("ue-demo");

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "TTS|连接", meta = (DisplayName = "断线自动重连", ToolTip = "启用后，非手动断开的连接会在等待指定时间后自动重新连接。断线期间正在处理的语音轮次会被丢弃。"))
	bool bAutoReconnect = true;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "TTS|连接", meta = (DisplayName = "重连等待秒数", ToolTip = "连接意外断开后，自动发起下一次连接前等待的秒数。仅在“断线自动重连”启用时生效。", Units = "s", ClampMin = "0.1", UIMin = "0.5", UIMax = "10.0"))
	float ReconnectDelaySeconds = 2.0f;

	UPROPERTY(BlueprintAssignable, Category = "TTS|事件", meta = (DisplayName = "连接状态改变", ToolTip = "当 TTS 连接阶段发生变化时触发。输出“新状态”用于判断何时可以开始提交语音。"))
	FStreamingTTSConnectionStateDelegate OnConnectionStateChanged;

	UPROPERTY(BlueprintAssignable, Category = "TTS|事件", meta = (DisplayName = "TTS 错误", ToolTip = "连接、协议、文本提交、服务端合成或本地播放发生错误时触发。输出错误信息可直接用于中文调试提示。"))
	FStreamingTTSErrorDelegate OnTTSError;

	UPROPERTY(BlueprintAssignable, Category = "TTS|事件", meta = (DisplayName = "服务端已接受文本段", ToolTip = "服务端确认接管某个文本段后触发。此后该文本段由服务端负责生成音频或返回终止错误；输出语音轮次 ID 和文本段 ID。"))
	FStreamingTTSSegmentDelegate OnSegmentAccepted;

	UPROPERTY(BlueprintAssignable, Category = "TTS|事件", meta = (DisplayName = "语音开始播放", ToolTip = "当前语音轮次的第一批 PCM 数据进入 Unreal 音频播放后触发一次。输出对应的语音轮次 ID。"))
	FStreamingTTSGenerationDelegate OnSpeechStarted;

	UPROPERTY(BlueprintAssignable, Category = "TTS|事件", meta = (DisplayName = "本地语音队列已消费", ToolTip = "服务端已发送完成且程序化音频队列已被音频生成线程消费；不保证扬声器在此刻已经物理发声完毕。"))
	FStreamingTTSGenerationDelegate OnSpeechCompleted;

	UFUNCTION(BlueprintCallable, Category = "TTS|连接", meta = (DisplayName = "连接 TTS 服务", ToolTip = "使用“TTS WebSocket 地址”连接后端并开始协议协商。请等待“连接状态改变”为“已就绪”后再开始语音轮次。"))
	void Connect();

	UFUNCTION(BlueprintCallable, Category = "TTS|连接", meta = (DisplayName = "断开 TTS 服务", ToolTip = "手动取消当前语音、关闭 WebSocket，并阻止本次断开触发自动重连。"))
	void Disconnect();

	UFUNCTION(BlueprintCallable, Category = "TTS|语音", meta = (DisplayName = "开始 TTS 语音轮次", ToolTip = "创建一个新的语音轮次并向服务端发送声音和语言设置。组件必须处于“已就绪”状态；失败返回 -1。", ReturnDisplayName = "语音轮次 ID"))
	int64 BeginSpeechTurn(UPARAM(DisplayName = "声音 ID") const FString& VoiceId, UPARAM(DisplayName = "语言") const FString& Language = TEXT("Chinese"));

	UFUNCTION(BlueprintCallable, Category = "TTS|语音", meta = (DisplayName = "提交 TTS 文本段", ToolTip = "把一段完整、可朗读的文本加入当前语音轮次。组件会保留文本直到服务端确认接收，并在背压解除后自动重试。", ReturnDisplayName = "是否加入发送队列"))
	bool QueueTextSegment(UPARAM(DisplayName = "文本") const FString& Text);

	UFUNCTION(BlueprintCallable, Category = "TTS|语音", meta = (DisplayName = "结束 TTS 文本输入", ToolTip = "声明当前轮次不会再提交新文本。组件会等待所有本地文本段被服务端确认接收后，再自动发送结束消息。", ReturnDisplayName = "是否已请求结束"))
	bool FinishSpeechTurn();

	UFUNCTION(BlueprintCallable, Category = "TTS|语音", meta = (DisplayName = "取消当前 TTS 语音", ToolTip = "取消当前服务端合成任务，清除尚未接收的文本，停止本地旧音频，并忽略该轮次迟到的音频帧。"))
	void CancelSpeechTurn();

	UFUNCTION(BlueprintCallable, Category = "TTS|播放", meta = (DisplayName = "重置 TTS 音频播放", ToolTip = "立即停止并清空本地程序化音频播放队列，但不会单独取消服务端正在进行的语音轮次。需要完整取消时请调用“取消当前 TTS 语音”。"))
	void ResetAudioPlayback();

	UFUNCTION(BlueprintPure, Category = "TTS|连接", meta = (DisplayName = "获取 TTS 连接状态", ToolTip = "返回当前 WebSocket 连接和协议协商状态。只有“已就绪”状态可以开始新的语音轮次。", ReturnDisplayName = "连接状态"))
	EStreamingTTSConnectionState GetConnectionState() const { return ConnectionState; }

	UFUNCTION(BlueprintPure, Category = "TTS|语音", meta = (DisplayName = "获取当前语音轮次 ID", ToolTip = "返回当前活动语音轮次的唯一编号；没有活动轮次时通常为 0。该编号用于识别和过滤迟到的旧音频。", ReturnDisplayName = "语音轮次 ID"))
	int64 GetActiveGenerationId() const { return static_cast<int64>(ActiveGenerationId); }

	UFUNCTION(BlueprintPure, Category = "TTS|播放", meta = (DisplayName = "获取 TTS 播放组件", ToolTip = "返回内部负责 PCM16 程序化播放的组件，可用于查询待播放字节数或播放状态。", ReturnDisplayName = "音频播放组件"))
	UTTSAudioPlaybackComponent* GetPlaybackComponent() const { return PlaybackComponent; }

#if WITH_DEV_AUTOMATION_TESTS
	void TestStartTurn(uint64 GenerationId);
	void TestStartPendingTurn(uint64 GenerationId);
	bool TestConsumeBinaryFrame(TConstArrayView<uint8> Bytes, FString& OutError);
	void TestHandleControlMessage(const FString& Message) { HandleControlMessage(Message); }
	void TestHandleBinaryFragment(TConstArrayView<uint8> Bytes, bool bLast) { HandleSocketBinaryMessage(Bytes.GetData(), Bytes.Num(), bLast); }
	void TestHandleSocketClosed() { HandleSocketClosed(1006, TEXT("test disconnect"), false); }
	void TestAddPendingSegment(uint32 SegmentId, const FString& Text, bool bSent) { FPendingTextSegment& Pending = PendingTextSegments.AddDefaulted_GetRef(); Pending.SegmentId = SegmentId; Pending.Text = Text; Pending.bSent = bSent; }
	void TestRetryBackpressuredSegment() { RetryBackpressuredSegment(); }
	bool TestIsTurnActive() const { return bTurnActive; }
	bool TestIsBackpressured() const { return bBackpressured; }
	bool TestPendingSegmentMatches(uint32 SegmentId, const FString& Text, bool bExpectedSent) const { return PendingTextSegments.Num() == 1 && PendingTextSegments[0].SegmentId == SegmentId && PendingTextSegments[0].Text == Text && PendingTextSegments[0].bSent == bExpectedSent; }
	uint64 TestGetCancellingGenerationId() const { return CancellingGenerationId; }
	bool TestIsStartPendingForCancellation() const { return bStartPendingForCancellation; }
	void TestMarkRemoteCompleted();
#endif

protected:
	virtual void BeginPlay() override;
	virtual void EndPlay(const EEndPlayReason::Type EndPlayReason) override;

private:
	void SetConnectionState(EStreamingTTSConnectionState NewState);
	void CreatePlaybackComponent();
	void BindSocketCallbacks();
	void SendHello();
	bool SendTurnStart();
	void PumpPendingSegments();
	void TrySendFinish();
	void ScheduleSegmentRetry(double RetryAfterMs);
	void RetryBackpressuredSegment();
	bool SendJson(const TSharedRef<class FJsonObject>& Object);
	bool ConsumeBinaryFrame(TConstArrayView<uint8> Bytes, FString& OutError);
	void HandleControlMessage(const FString& Message);
	void HandleSocketConnected();
	void HandleSocketConnectionError(const FString& Error);
	void HandleSocketClosed(int32 StatusCode, const FString& Reason, bool bWasClean);
	void HandleSocketMessage(const FString& Message);
	void HandleSocketBinaryMessage(const void* Data, SIZE_T Size, bool bIsLastFragment);
	void ScheduleReconnect();
	void ReportError(const FString& Message);
	void ResetTurnState(bool bResetPlayback);
	void CheckLocalCompletion();
	void HandleTurnTerminal(uint64 GenerationId, bool bCancelled, const FString& FailureMessage);

	UFUNCTION()
	void HandlePlaybackStarted();

	UFUNCTION()
	void HandlePlaybackDrained();

	UPROPERTY(Transient)
	TObjectPtr<UTTSAudioPlaybackComponent> PlaybackComponent;

	TSharedPtr<IWebSocket> Socket;
	FTimerHandle ReconnectTimer;
	FTimerHandle SegmentRetryTimer;
	EStreamingTTSConnectionState ConnectionState = EStreamingTTSConnectionState::Disconnected;
	uint64 LastGenerationId = 0;
	uint64 ActiveGenerationId = 0;
	uint32 NextSegmentToSubmit = 0;
	uint32 ExpectedAudioSegment = 0;
	uint32 ExpectedAudioChunk = 0;
	struct FPendingTextSegment
	{
		uint32 SegmentId = 0;
		FString Text;
		bool bSent = false;
	};
	TArray<FPendingTextSegment> PendingTextSegments;
	int32 ServerWindowRemaining = 8;
	int32 ServerMaxSegmentCodepoints = 512;
	int32 ServerMaxSegmentUtf8Bytes = 2048;
	uint64 CancellingGenerationId = 0;
	FString PendingVoiceId;
	FString PendingLanguage;
	bool bTurnActive = false;
	bool bTurnStartedAck = false;
	bool bFinishRequested = false;
	bool bFinishSent = false;
	bool bStartPendingForCancellation = false;
	bool bBackpressured = false;
	bool bRemoteTurnCompleted = false;
	bool bManualDisconnect = false;
	bool bSpeechStartedForTurn = false;
	TArray<uint8> PendingRawFrame;
};
