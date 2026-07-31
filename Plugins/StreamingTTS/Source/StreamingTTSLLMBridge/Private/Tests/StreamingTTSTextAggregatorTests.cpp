#if WITH_DEV_AUTOMATION_TESTS

#include "LLMTTSSpeechCoordinatorComponent.h"
#include "Misc/AutomationTest.h"
#include "StreamingTTSTextAggregator.h"
#include "UObject/UnrealType.h"

namespace
{
	bool ContainsChineseBridgeDescription(const FString& Text)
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
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FStreamingTTSBridgeChineseMetadataTest, "StreamingTTS.Metadata.ChineseLLMBridgeDescriptions", EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)
bool FStreamingTTSBridgeChineseMetadataTest::RunTest(const FString& Parameters)
{
	UClass* Class = ULLMTTSSpeechCoordinatorComponent::StaticClass();
	TestTrue(TEXT("Coordinator has a Chinese class display name"), ContainsChineseBridgeDescription(Class->GetDisplayNameText().ToString()));
	TestTrue(TEXT("Coordinator has a Chinese class tooltip"), ContainsChineseBridgeDescription(Class->GetToolTipText().ToString()));

	for (TFieldIterator<FProperty> It(Class); It; ++It)
	{
		FProperty* Property = *It;
		if (Property->GetOwnerClass() != Class || !Property->HasAnyPropertyFlags(CPF_BlueprintVisible))
		{
			continue;
		}
		TestTrue(*FString::Printf(TEXT("Coordinator.%s has a Chinese display name"), *Property->GetName()), ContainsChineseBridgeDescription(Property->GetDisplayNameText().ToString()));
		TestTrue(*FString::Printf(TEXT("Coordinator.%s explains its purpose in Chinese"), *Property->GetName()), ContainsChineseBridgeDescription(Property->GetToolTipText().ToString()));
	}

	for (TFieldIterator<UFunction> It(Class); It; ++It)
	{
		UFunction* Function = *It;
		if (Function->GetOwnerClass() != Class || !Function->HasAnyFunctionFlags(FUNC_BlueprintCallable | FUNC_BlueprintPure))
		{
			continue;
		}
		TestTrue(*FString::Printf(TEXT("Coordinator.%s has a Chinese display name"), *Function->GetName()), ContainsChineseBridgeDescription(Function->GetDisplayNameText().ToString()));
		TestTrue(*FString::Printf(TEXT("Coordinator.%s explains its purpose in Chinese"), *Function->GetName()), ContainsChineseBridgeDescription(Function->GetToolTipText().ToString()));
		if (Function->GetReturnProperty() != nullptr)
		{
			TestTrue(*FString::Printf(TEXT("Coordinator.%s has a Chinese return label"), *Function->GetName()), ContainsChineseBridgeDescription(Function->GetMetaData(TEXT("ReturnDisplayName"))));
		}
	}
	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FStreamingTTSShortFragmentAggregationTest, "StreamingTTS.LLMBridge.ShortFragmentAggregation", EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)
bool FStreamingTTSShortFragmentAggregationTest::RunTest(const FString& Parameters)
{
	FStreamingTTSTextAggregator Aggregator(8, 60);
	TestEqual(TEXT("First short fragment remains buffered"), Aggregator.Push(TEXT("你好")).Num(), 0);
	TestEqual(TEXT("Second short fragment remains buffered"), Aggregator.Push(TEXT("很高兴")).Num(), 0);
	const TArray<FString> Ready = Aggregator.Push(TEXT("见到你。"));
	TestEqual(TEXT("Fragments combine into one readable segment"), Ready.Num(), 1);
	if (Ready.Num() == 1)
	{
		TestEqual(TEXT("Combined text is unchanged"), Ready[0], FString(TEXT("你好很高兴见到你。")));
	}
	TestTrue(TEXT("Aggregator is empty after emission"), Aggregator.IsEmpty());

	FStreamingTTSTextAggregator BoundaryAggregator(20, 60);
	const TArray<FString> Punctuated = BoundaryAggregator.Push(TEXT("好的。"));
	TestEqual(TEXT("Strong punctuation flushes even a short sentence"), Punctuated.Num(), 1);
	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FStreamingTTSUnicodeAggregationTest, "StreamingTTS.LLMBridge.UnicodeAndWhitespace", EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)
bool FStreamingTTSUnicodeAggregationTest::RunTest(const FString& Parameters)
{
	FStreamingTTSTextAggregator Spaces(20, 60);
	Spaces.Push(TEXT("Hello "));
	Spaces.Push(TEXT("world"));
	TestEqual(TEXT("Semantic inter-fragment whitespace is preserved"), Spaces.Flush(), FString(TEXT("Hello world")));

	FString Emoji;
	for (int32 Index = 0; Index < 512; ++Index) Emoji += TEXT("\U0001F642");
	FStreamingTTSTextAggregator Unicode(512, 512);
	const TArray<FString> Ready = Unicode.Push(Emoji + TEXT("。"));
	TestEqual(TEXT("512 supplementary code points split without cutting a surrogate pair"), Ready.Num(), 2);
	if (Ready.Num() == 2)
	{
		TestEqual(TEXT("First segment retains every emoji UTF-16 code unit"), Ready[0].Len(), 1024);
		TestEqual(TEXT("Second segment retains punctuation"), Ready[1], FString(TEXT("。")));
	}
	return true;
}

#endif
