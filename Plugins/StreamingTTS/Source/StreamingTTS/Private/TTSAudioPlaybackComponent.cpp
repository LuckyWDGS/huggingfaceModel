#include "TTSAudioPlaybackComponent.h"

#include "Components/AudioComponent.h"
#include "GameFramework/Actor.h"
#include "Sound/SoundWaveProcedural.h"
#include "StreamingTTSProtocol.h"

UTTSAudioPlaybackComponent::UTTSAudioPlaybackComponent()
{
	PrimaryComponentTick.bCanEverTick = true;
	PrimaryComponentTick.TickInterval = 0.02f;
}

void UTTSAudioPlaybackComponent::BeginPlay()
{
	Super::BeginPlay();
	EnsurePlaybackObjects();
}

void UTTSAudioPlaybackComponent::EnsurePlaybackObjects()
{
	if (ProceduralSound == nullptr)
	{
		ProceduralSound = NewObject<USoundWaveProcedural>(this);
		ProceduralSound->NumChannels = StreamingTTSProtocol::Channels;
		ProceduralSound->SetSampleRate(StreamingTTSProtocol::SampleRate);
		ProceduralSound->Duration = INDEFINITELY_LOOPING_DURATION;
		ProceduralSound->SoundGroup = SOUNDGROUP_Voice;
		ProceduralSound->bLooping = false;
		ProceduralSound->bCanProcessAsync = true;
	}
	if (AudioComponent == nullptr && GetOwner() != nullptr)
	{
		AudioComponent = NewObject<UAudioComponent>(GetOwner(), TEXT("StreamingTTSAudio"));
		AudioComponent->bAutoActivate = false;
		AudioComponent->SetSound(ProceduralSound);
		AudioComponent->RegisterComponent();
	}
}

void UTTSAudioPlaybackComponent::BeginNewGeneration()
{
	if (AudioComponent != nullptr)
	{
		AudioComponent->Stop();
		AudioComponent->SetSound(nullptr);
	}
	if (ProceduralSound != nullptr)
	{
		RetiredSounds.Add(ProceduralSound);
		if (RetiredSounds.Num() > 4) RetiredSounds.RemoveAt(0, RetiredSounds.Num() - 4, EAllowShrinking::No);
	}
	ProceduralSound = nullptr;
	EnsurePlaybackObjects();
	if (AudioComponent != nullptr)
	{
		AudioComponent->SetSound(ProceduralSound);
	}
	bStartedSinceReset = false;
	bDrainedBroadcast = true;
}

bool UTTSAudioPlaybackComponent::QueuePcm16(const TConstArrayView<uint8> PcmBytes)
{
	if (PcmBytes.IsEmpty() || (PcmBytes.Num() % 2) != 0)
	{
		return false;
	}
	EnsurePlaybackObjects();
	if (ProceduralSound == nullptr)
	{
		return false;
	}
	ProceduralSound->QueueAudio(PcmBytes.GetData(), PcmBytes.Num());
	bDrainedBroadcast = false;
	if (AudioComponent != nullptr && !AudioComponent->IsPlaying())
	{
		AudioComponent->Play();
	}
	if (!bStartedSinceReset)
	{
		bStartedSinceReset = true;
		OnPlaybackStarted.Broadcast();
	}
	return true;
}

void UTTSAudioPlaybackComponent::ResetPlayback()
{
	BeginNewGeneration();
}

int32 UTTSAudioPlaybackComponent::GetQueuedAudioBytes() const
{
	return ProceduralSound != nullptr ? ProceduralSound->GetAvailableAudioByteCount() : 0;
}

bool UTTSAudioPlaybackComponent::IsTTSPlaying() const
{
	return GetQueuedAudioBytes() > 0 || (AudioComponent != nullptr && AudioComponent->IsPlaying());
}

void UTTSAudioPlaybackComponent::TickComponent(const float DeltaTime, const ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction)
{
	Super::TickComponent(DeltaTime, TickType, ThisTickFunction);
	if (!bDrainedBroadcast && GetQueuedAudioBytes() == 0)
	{
		bDrainedBroadcast = true;
		OnPlaybackDrained.Broadcast();
	}
}

void UTTSAudioPlaybackComponent::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
	if (AudioComponent != nullptr)
	{
		AudioComponent->Stop();
		AudioComponent->SetSound(nullptr);
		AudioComponent->DestroyComponent();
		AudioComponent = nullptr;
	}
	ProceduralSound = nullptr;
	RetiredSounds.Reset();
	Super::EndPlay(EndPlayReason);
}
