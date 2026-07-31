#pragma once

#include "Components/ActorComponent.h"
#include "CoreMinimal.h"
#include "TTSAudioPlaybackComponent.generated.h"

class UAudioComponent;
class USoundWaveProcedural;

DECLARE_DYNAMIC_MULTICAST_DELEGATE(FTTSAudioPlaybackEvent);

UCLASS(ClassGroup = (TTS), BlueprintType, meta = (BlueprintSpawnableComponent, DisplayName = "TTS 流式音频播放组件", ToolTip = "把服务端返回的 24 kHz 单声道 PCM16 数据送入 Unreal 程序化音频队列，并提供开始播放、队列排空和状态查询事件。通常由“流式 TTS 组件”自动创建和管理。"))
class STREAMINGTTS_API UTTSAudioPlaybackComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	UTTSAudioPlaybackComponent();

	UPROPERTY(BlueprintAssignable, Category = "TTS|播放", meta = (DisplayName = "音频开始播放", ToolTip = "重置或新语音轮次之后，第一批有效 PCM 数据进入播放队列时触发一次。"))
	FTTSAudioPlaybackEvent OnPlaybackStarted;

	UPROPERTY(BlueprintAssignable, Category = "TTS|播放", meta = (DisplayName = "音频队列已排空", ToolTip = "程序化音频队列中的数据已被音频线程消费完毕时触发；这不等同于扬声器已经物理播放到最后一个采样。"))
	FTTSAudioPlaybackEvent OnPlaybackDrained;

	UFUNCTION(BlueprintCallable, Category = "TTS|播放", meta = (DisplayName = "清空 TTS 音频队列", ToolTip = "停止当前音频组件，丢弃未播放 PCM，并为下一轮创建新的程序化音频对象。"))
	void ResetPlayback();

	/** Starts an isolated generation on a fresh procedural wave; the old audio-thread queue is never reused. */
	void BeginNewGeneration();

	UFUNCTION(BlueprintPure, Category = "TTS|播放", meta = (DisplayName = "获取待播放音频字节数", ToolTip = "返回当前程序化音频队列中尚未被音频线程消费的 PCM16 字节数。24 kHz 单声道下每 48000 字节约等于 1 秒音频。", ReturnDisplayName = "待播放字节数"))
	int32 GetQueuedAudioBytes() const;

	UFUNCTION(BlueprintPure, Category = "TTS|播放", meta = (DisplayName = "TTS 音频是否正在播放", ToolTip = "返回内部音频组件当前是否处于播放状态。该值不表示服务端是否仍在生成音频。", ReturnDisplayName = "正在播放"))
	bool IsTTSPlaying() const;

	bool QueuePcm16(TConstArrayView<uint8> PcmBytes);

protected:
	virtual void BeginPlay() override;
	virtual void EndPlay(const EEndPlayReason::Type EndPlayReason) override;
	virtual void TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction) override;

private:
	void EnsurePlaybackObjects();

	UPROPERTY(Transient)
	TObjectPtr<USoundWaveProcedural> ProceduralSound;

	UPROPERTY(Transient)
	TObjectPtr<UAudioComponent> AudioComponent;

	UPROPERTY(Transient)
	TArray<TObjectPtr<USoundWaveProcedural>> RetiredSounds;

	bool bStartedSinceReset = false;
	bool bDrainedBroadcast = true;
};
