#pragma once

#include "Components/ActorComponent.h"
#include "CoreMinimal.h"
#include "LLMTypes.h"
#include "StreamingTTSTextAggregator.h"
#include "LLMTTSSpeechCoordinatorComponent.generated.h"

class ULLMConversationComponent;
class UStreamingTTSComponent;

UCLASS(ClassGroup = (TTS), BlueprintType, Blueprintable, meta = (BlueprintSpawnableComponent, DisplayName = "LLM 到 TTS 语音协调组件", ToolTip = "监听 MultiProviderLLM 的可朗读文本段，把短片段聚合后提交给流式 TTS，并在 LLM 完成、打断或错误时自动结束或取消语音。推理过程文本不会被朗读。"))
class STREAMINGTTSLLMBRIDGE_API ULLMTTSSpeechCoordinatorComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	ULLMTTSSpeechCoordinatorComponent();

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "LLM 到 TTS", meta = (DisplayName = "LLM 对话组件", ToolTip = "要监听的 MultiProviderLLM 对话组件。留空时会在 BeginPlay 自动查找同一 Actor 上的组件。"))
	TObjectPtr<ULLMConversationComponent> ConversationComponent;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "LLM 到 TTS", meta = (DisplayName = "流式 TTS 组件", ToolTip = "负责发送文本和播放音频的流式 TTS 组件。留空时会在 BeginPlay 自动查找同一 Actor 上的组件。"))
	TObjectPtr<UStreamingTTSComponent> TTSComponent;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "LLM 到 TTS", meta = (DisplayName = "声音 ID", ToolTip = "后端已经注册并缓存的声音标识，例如 npc_01。它必须与调用后端声音注册接口时使用的 voice_id 完全一致。"))
	FString VoiceId = TEXT("npc_01");

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "LLM 到 TTS", meta = (DisplayName = "语言", ToolTip = "传给 TTS 模型的语言提示。中文对话保持 Chinese；需要其他语言时填写模型支持的语言名称。"))
	FString Language = TEXT("Chinese");

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "LLM 到 TTS|分段", meta = (DisplayName = "最短可读字符数", ToolTip = "短片段累计到至少多少个 Unicode 字符后，遇到合适标点即可提交给 TTS。数值越小首段越快，但语音可能更碎。", ClampMin = "1", ClampMax = "128"))
	int32 MinimumReadableCharacters = 8;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "LLM 到 TTS|分段", meta = (DisplayName = "单段最多字符数", ToolTip = "单次提交给 TTS 的文本段最大 Unicode 字符数。较短有利于降低等待和打断延迟，较长通常有利于语气连贯。", ClampMin = "8", ClampMax = "512"))
	int32 MaximumSegmentCharacters = 60;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "LLM 到 TTS|分段", meta = (DisplayName = "短句最长等待秒数", ToolTip = "缓冲区存在短文本但暂时没有达到提交条件时，最多等待多少秒就强制送入 TTS。数值越小响应越快，数值越大语句通常更完整。", Units = "s", ClampMin = "0.1", ClampMax = "2.0"))
	float MaximumAggregationWaitSeconds = 0.6f;

	UFUNCTION(BlueprintCallable, Category = "LLM 到 TTS", meta = (DisplayName = "绑定 LLM 与 TTS 组件", ToolTip = "解除旧绑定后，监听当前指定的 LLM 对话组件和流式 TTS 组件。两个引用都有效时返回成功。BeginPlay 会自动调用一次。", ReturnDisplayName = "是否绑定成功"))
	bool BindComponents();

	UFUNCTION(BlueprintCallable, Category = "LLM 到 TTS", meta = (DisplayName = "解除 LLM 与 TTS 绑定", ToolTip = "停止监听 LLM 事件并清空文本聚合状态。此函数只解除事件绑定，不会主动断开 TTS WebSocket。"))
	void UnbindComponents();

protected:
	virtual void BeginPlay() override;
	virtual void EndPlay(const EEndPlayReason::Type EndPlayReason) override;

private:
	bool EnsureSpeechTurn();
	void SubmitReady(const TArray<FString>& Segments);
	void FlushAndFinish();
	void CancelSpeech();
	void ScheduleAggregationFlush();

	UFUNCTION()
	void HandleTextSegment(const FString& Segment);

	UFUNCTION()
	void HandleTurnCompleted(const FString& FullText, const FString& FinishReason);

	UFUNCTION()
	void HandleTurnInterrupted(const FString& PartialResponse);

	UFUNCTION()
	void HandleConversationError(const FLLMRequestError& Error);

	UFUNCTION()
	void HandleAggregationTimeout();

	TUniquePtr<FStreamingTTSTextAggregator> Aggregator;
	bool bBound = false;
	bool bSpeechTurnStarted = false;
	bool bLLMInputOpen = false;
	FTimerHandle AggregationTimer;
};
