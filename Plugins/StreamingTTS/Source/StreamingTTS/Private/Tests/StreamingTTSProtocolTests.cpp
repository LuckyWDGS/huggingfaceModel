#if WITH_DEV_AUTOMATION_TESTS

#include "Misc/AutomationTest.h"
#include "StreamingTTSComponent.h"
#include "StreamingTTSProtocol.h"
#include "TTSAudioPlaybackComponent.h"
#include "UObject/UnrealType.h"

namespace
{
	bool ContainsChineseDescription(const FString& Text)
	{
		for (const TCHAR Character : Text)
		{
			if (Character >= 0x3400 && Character <= 0x9FFF)
			{
				return true;
			}
		}
		return false;
	}

	void TestBlueprintClassChineseMetadata(FAutomationTestBase& Test, UClass* Class)
	{
		Test.TestTrue(*FString::Printf(TEXT("%s has a Chinese class display name"), *Class->GetName()), ContainsChineseDescription(Class->GetDisplayNameText().ToString()));
		Test.TestTrue(*FString::Printf(TEXT("%s has a Chinese class tooltip"), *Class->GetName()), ContainsChineseDescription(Class->GetToolTipText().ToString()));

		for (TFieldIterator<FProperty> It(Class); It; ++It)
		{
			FProperty* Property = *It;
			if (Property->GetOwnerClass() != Class || !Property->HasAnyPropertyFlags(CPF_BlueprintVisible | CPF_BlueprintAssignable))
			{
				continue;
			}
			Test.TestTrue(*FString::Printf(TEXT("%s.%s has a Chinese display name"), *Class->GetName(), *Property->GetName()), ContainsChineseDescription(Property->GetDisplayNameText().ToString()));
			Test.TestTrue(*FString::Printf(TEXT("%s.%s explains its purpose in Chinese"), *Class->GetName(), *Property->GetName()), ContainsChineseDescription(Property->GetToolTipText().ToString()));
		}

		for (TFieldIterator<UFunction> It(Class); It; ++It)
		{
			UFunction* Function = *It;
			if (Function->GetOwnerClass() != Class || !Function->HasAnyFunctionFlags(FUNC_BlueprintCallable | FUNC_BlueprintPure))
			{
				continue;
			}
			Test.TestTrue(*FString::Printf(TEXT("%s.%s has a Chinese display name"), *Class->GetName(), *Function->GetName()), ContainsChineseDescription(Function->GetDisplayNameText().ToString()));
			Test.TestTrue(*FString::Printf(TEXT("%s.%s explains its purpose in Chinese"), *Class->GetName(), *Function->GetName()), ContainsChineseDescription(Function->GetToolTipText().ToString()));
			if (Function->GetReturnProperty() != nullptr)
			{
				Test.TestTrue(*FString::Printf(TEXT("%s.%s has a Chinese return label"), *Class->GetName(), *Function->GetName()), ContainsChineseDescription(Function->GetMetaData(TEXT("ReturnDisplayName"))));
			}
		}
	}
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FStreamingTTSChineseMetadataTest, "StreamingTTS.Metadata.ChineseBlueprintDescriptions", EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)
bool FStreamingTTSChineseMetadataTest::RunTest(const FString& Parameters)
{
	TestBlueprintClassChineseMetadata(*this, UStreamingTTSComponent::StaticClass());
	TestBlueprintClassChineseMetadata(*this, UTTSAudioPlaybackComponent::StaticClass());

	const UEnum* ConnectionStateEnum = StaticEnum<EStreamingTTSConnectionState>();
	TestNotNull(TEXT("Connection-state enum is reflected"), ConnectionStateEnum);
	if (ConnectionStateEnum != nullptr)
	{
		TestTrue(TEXT("Connection-state enum has a Chinese display name"), ContainsChineseDescription(ConnectionStateEnum->GetDisplayNameTextByIndex(0).ToString()));
		for (int32 Index = 0; Index < ConnectionStateEnum->NumEnums() - 1; ++Index)
		{
			TestTrue(*FString::Printf(TEXT("Connection-state value %d has a Chinese tooltip"), Index), ContainsChineseDescription(ConnectionStateEnum->GetToolTipTextByIndex(Index).ToString()));
		}
	}
	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FStreamingTTSFramingValidationTest, "StreamingTTS.Protocol.FramingValidation", EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)
bool FStreamingTTSFramingValidationTest::RunTest(const FString& Parameters)
{
	const TArray<uint8> Pcm = { 0x01, 0x00, 0x02, 0x00 };
	const TArray<uint8> Valid = FStreamingTTSProtocol::BuildAudioFrame(42, 0, 0, StreamingTTSProtocol::FlagBegin | StreamingTTSProtocol::FlagEnd, Pcm);
	FStreamingTTSAudioFrame Parsed;
	FString Error;
	TestTrue(TEXT("A valid 36-byte-header frame parses"), FStreamingTTSProtocol::ParseAudioFrame(Valid.GetData(), Valid.Num(), Parsed, Error));
	TestEqual(TEXT("Generation is little-endian decoded"), Parsed.GenerationId, uint64(42));
	TestEqual(TEXT("PCM payload survives"), Parsed.PcmBytes, Pcm);

	for (int32 Size = 0; Size < StreamingTTSProtocol::HeaderSize; ++Size)
	{
		TestFalse(*FString::Printf(TEXT("Truncated size %d is rejected"), Size), FStreamingTTSProtocol::ParseAudioFrame(Valid.GetData(), Size, Parsed, Error));
	}
	TArray<uint8> WrongMagic = Valid;
	WrongMagic[0] = 'X';
	TestFalse(TEXT("Wrong magic is rejected"), FStreamingTTSProtocol::ParseAudioFrame(WrongMagic.GetData(), WrongMagic.Num(), Parsed, Error));
	TArray<uint8> WrongFormat = Valid;
	WrongFormat[24] = 0;
	TestFalse(TEXT("Wrong sample rate is rejected"), FStreamingTTSProtocol::ParseAudioFrame(WrongFormat.GetData(), WrongFormat.Num(), Parsed, Error));
	TArray<uint8> WrongLength = Valid;
	WrongLength[32] = 20;
	TestFalse(TEXT("Payload length mismatch is rejected"), FStreamingTTSProtocol::ParseAudioFrame(WrongLength.GetData(), WrongLength.Num(), Parsed, Error));
	TArray<uint8> UnknownFlags = Valid;
	UnknownFlags[6] = 0x80;
	TestFalse(TEXT("Unknown flags are rejected"), FStreamingTTSProtocol::ParseAudioFrame(UnknownFlags.GetData(), UnknownFlags.Num(), Parsed, Error));
	TArray<uint8> OddPayload = Valid;
	OddPayload.RemoveAt(OddPayload.Num() - 1);
	OddPayload[32] = 3;
	TestFalse(TEXT("Odd PCM16 payload is rejected"), FStreamingTTSProtocol::ParseAudioFrame(OddPayload.GetData(), OddPayload.Num(), Parsed, Error));
	const TArray<uint8> BadBegin = FStreamingTTSProtocol::BuildAudioFrame(42, 0, 1, StreamingTTSProtocol::FlagBegin, Pcm);
	TestFalse(TEXT("Begin on nonzero chunk is rejected"), FStreamingTTSProtocol::ParseAudioFrame(BadBegin.GetData(), BadBegin.Num(), Parsed, Error));
	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FStreamingTTSControlStateTest, "StreamingTTS.Control.StringIdsAndStartRejection", EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)
bool FStreamingTTSControlStateTest::RunTest(const FString& Parameters)
{
	UStreamingTTSComponent* Component = NewObject<UStreamingTTSComponent>();
	Component->TestStartPendingTurn(184467);
	Component->TestHandleControlMessage(TEXT("{\"type\":\"error\",\"generation_id\":\"184467\",\"code\":\"unknown_voice\",\"message\":\"bad voice\",\"retryable\":false}"));
	TestFalse(TEXT("String-scoped start rejection clears local active state"), Component->TestIsTurnActive());
	Component->TestStartTurn(99);
	Component->TestHandleControlMessage(TEXT("{\"type\":\"backpressure\",\"generation_id\":\"99\",\"pending_segments\":0,\"window_remaining\":2}"));
	TestFalse(TEXT("Positive backpressure window resumes immediately"), Component->TestIsBackpressured());
	Component->TestAddPendingSegment(7, TEXT("必须保留并重试的文本"), true);
	Component->TestHandleControlMessage(TEXT("{\"type\":\"backpressure\",\"generation_id\":\"99\",\"pending_segments\":8,\"window_remaining\":0,\"retry_after_ms\":100}"));
	TestTrue(TEXT("Zero-window backpressure pauses submission"), Component->TestIsBackpressured());
	TestTrue(TEXT("Backpressure-only event retains the same id and text for retry"), Component->TestPendingSegmentMatches(7, TEXT("必须保留并重试的文本"), false));
	Component->TestRetryBackpressuredSegment();
	TestFalse(TEXT("Retry callback reopens the local submission gate"), Component->TestIsBackpressured());
	Component->CancelSpeechTurn();
	TestTrue(TEXT("Cancellation records the connection-scoped generation"), Component->TestGetCancellingGenerationId() != 0);
	Component->TestHandleSocketClosed();
	TestEqual(TEXT("Disconnect clears an acknowledgement that can no longer arrive"), Component->TestGetCancellingGenerationId(), uint64(0));
	TestFalse(TEXT("Disconnect clears a deferred replacement start"), Component->TestIsStartPendingForCancellation());
	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FStreamingTTSBinaryFragmentTest, "StreamingTTS.Protocol.BinaryFragmentReassembly", EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)
bool FStreamingTTSBinaryFragmentTest::RunTest(const FString& Parameters)
{
	UStreamingTTSComponent* Component = NewObject<UStreamingTTSComponent>();
	Component->TestStartTurn(12);
	const TArray<uint8> Pcm = { 0, 0, 1, 0 };
	const TArray<uint8> Frame = FStreamingTTSProtocol::BuildAudioFrame(12, 0, 0, StreamingTTSProtocol::FlagBegin | StreamingTTSProtocol::FlagEnd, Pcm);
	Component->TestHandleBinaryFragment(MakeArrayView(Frame.GetData(), 17), false);
	TestEqual(TEXT("Incomplete logical message queues no audio"), Component->GetPlaybackComponent()->GetQueuedAudioBytes(), 0);
	Component->TestHandleBinaryFragment(MakeArrayView(Frame.GetData() + 17, Frame.Num() - 17), true);
	TestEqual(TEXT("Final fragment parses the complete logical message"), Component->GetPlaybackComponent()->GetQueuedAudioBytes(), Pcm.Num());
	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FStreamingTTSOrderingAndStaleTest, "StreamingTTS.Protocol.OrderingAndStaleGeneration", EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)
bool FStreamingTTSOrderingAndStaleTest::RunTest(const FString& Parameters)
{
	UStreamingTTSComponent* Component = NewObject<UStreamingTTSComponent>();
	Component->TestStartTurn(7);
	const TArray<uint8> Pcm = { 0, 0 };
	FString Error;
	const TArray<uint8> Stale = FStreamingTTSProtocol::BuildAudioFrame(6, 0, 0, StreamingTTSProtocol::FlagBegin | StreamingTTSProtocol::FlagEnd, Pcm);
	TestFalse(TEXT("Stale generation is silently discarded"), Component->TestConsumeBinaryFrame(Stale, Error));
	TestTrue(TEXT("Stale generation is not a protocol error"), Error.IsEmpty());

	const TArray<uint8> OutOfOrder = FStreamingTTSProtocol::BuildAudioFrame(7, 0, 1, StreamingTTSProtocol::FlagEnd, Pcm);
	TestFalse(TEXT("Chunk one before chunk zero is rejected"), Component->TestConsumeBinaryFrame(OutOfOrder, Error));
	TestFalse(TEXT("Ordering rejection explains the error"), Error.IsEmpty());

	const TArray<uint8> First = FStreamingTTSProtocol::BuildAudioFrame(7, 0, 0, StreamingTTSProtocol::FlagBegin, Pcm);
	const TArray<uint8> Last = FStreamingTTSProtocol::BuildAudioFrame(7, 0, 1, StreamingTTSProtocol::FlagEnd, Pcm);
	TestTrue(TEXT("First ordered chunk is accepted"), Component->TestConsumeBinaryFrame(First, Error));
	TestTrue(TEXT("Final ordered chunk is accepted"), Component->TestConsumeBinaryFrame(Last, Error));
	const TArray<uint8> NextSegment = FStreamingTTSProtocol::BuildAudioFrame(7, 1, 0, StreamingTTSProtocol::FlagBegin | StreamingTTSProtocol::FlagEnd, Pcm);
	TestTrue(TEXT("Next segment starts at chunk zero"), Component->TestConsumeBinaryFrame(NextSegment, Error));
	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FStreamingTTSCancellationResetTest, "StreamingTTS.Playback.CancellationReset", EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)
bool FStreamingTTSCancellationResetTest::RunTest(const FString& Parameters)
{
	UStreamingTTSComponent* Component = NewObject<UStreamingTTSComponent>();
	Component->TestStartTurn(10);
	const TArray<uint8> Pcm = { 0, 0, 1, 0 };
	const TArray<uint8> Frame = FStreamingTTSProtocol::BuildAudioFrame(10, 0, 0, StreamingTTSProtocol::FlagBegin | StreamingTTSProtocol::FlagEnd, Pcm);
	FString Error;
	TestTrue(TEXT("Audio queues before cancellation"), Component->TestConsumeBinaryFrame(Frame, Error));
	TestTrue(TEXT("Procedural queue contains bytes"), Component->GetPlaybackComponent()->GetQueuedAudioBytes() > 0);
	Component->CancelSpeechTurn();
	TestEqual(TEXT("Cancellation resets the procedural queue"), Component->GetPlaybackComponent()->GetQueuedAudioBytes(), 0);
	TestFalse(TEXT("Late audio from cancelled generation is discarded"), Component->TestConsumeBinaryFrame(Frame, Error));
	return true;
}

#endif
