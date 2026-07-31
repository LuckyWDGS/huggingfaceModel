#include "LLMTTSSpeechCoordinatorComponent.h"

#include "LLMConversationComponent.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "StreamingTTSComponent.h"
#include "TimerManager.h"

ULLMTTSSpeechCoordinatorComponent::ULLMTTSSpeechCoordinatorComponent()
{
	PrimaryComponentTick.bCanEverTick = false;
}

void ULLMTTSSpeechCoordinatorComponent::BeginPlay()
{
	Super::BeginPlay();
	if (AActor* Owner = GetOwner())
	{
		if (ConversationComponent == nullptr) ConversationComponent = Owner->FindComponentByClass<ULLMConversationComponent>();
		if (TTSComponent == nullptr) TTSComponent = Owner->FindComponentByClass<UStreamingTTSComponent>();
	}
	BindComponents();
}

bool ULLMTTSSpeechCoordinatorComponent::BindComponents()
{
	UnbindComponents();
	if (ConversationComponent == nullptr || TTSComponent == nullptr)
	{
		return false;
	}
	Aggregator = MakeUnique<FStreamingTTSTextAggregator>(MinimumReadableCharacters, MaximumSegmentCharacters);
	ConversationComponent->OnTextSegment.AddDynamic(this, &ULLMTTSSpeechCoordinatorComponent::HandleTextSegment);
	ConversationComponent->OnTurnCompleted.AddDynamic(this, &ULLMTTSSpeechCoordinatorComponent::HandleTurnCompleted);
	ConversationComponent->OnTurnInterrupted.AddDynamic(this, &ULLMTTSSpeechCoordinatorComponent::HandleTurnInterrupted);
	ConversationComponent->OnConversationError.AddDynamic(this, &ULLMTTSSpeechCoordinatorComponent::HandleConversationError);
	// Deliberately no OnReasoningDelta binding: private chain-of-thought is never spoken.
	bBound = true;
	return true;
}

void ULLMTTSSpeechCoordinatorComponent::UnbindComponents()
{
	if (bBound && ConversationComponent != nullptr)
	{
		ConversationComponent->OnTextSegment.RemoveDynamic(this, &ULLMTTSSpeechCoordinatorComponent::HandleTextSegment);
		ConversationComponent->OnTurnCompleted.RemoveDynamic(this, &ULLMTTSSpeechCoordinatorComponent::HandleTurnCompleted);
		ConversationComponent->OnTurnInterrupted.RemoveDynamic(this, &ULLMTTSSpeechCoordinatorComponent::HandleTurnInterrupted);
		ConversationComponent->OnConversationError.RemoveDynamic(this, &ULLMTTSSpeechCoordinatorComponent::HandleConversationError);
	}
	bBound = false;
	bSpeechTurnStarted = false;
	bLLMInputOpen = false;
	if (Aggregator) Aggregator->Reset();
}

bool ULLMTTSSpeechCoordinatorComponent::EnsureSpeechTurn()
{
	if (bSpeechTurnStarted)
	{
		return true;
	}
	if (TTSComponent == nullptr || TTSComponent->BeginSpeechTurn(VoiceId, Language) < 0)
	{
		return false;
	}
	bSpeechTurnStarted = true;
	bLLMInputOpen = true;
	return true;
}

void ULLMTTSSpeechCoordinatorComponent::HandleTextSegment(const FString& Segment)
{
	if (!Aggregator)
	{
		Aggregator = MakeUnique<FStreamingTTSTextAggregator>(MinimumReadableCharacters, MaximumSegmentCharacters);
	}
	if (EnsureSpeechTurn()) SubmitReady(Aggregator->Push(Segment));
	ScheduleAggregationFlush();
}

void ULLMTTSSpeechCoordinatorComponent::ScheduleAggregationFlush()
{
	if (GetWorld() == nullptr) return;
	GetWorld()->GetTimerManager().ClearTimer(AggregationTimer);
	if (bLLMInputOpen && Aggregator && !Aggregator->IsEmpty())
	{
		GetWorld()->GetTimerManager().SetTimer(AggregationTimer, this, &ULLMTTSSpeechCoordinatorComponent::HandleAggregationTimeout, MaximumAggregationWaitSeconds, false);
	}
}

void ULLMTTSSpeechCoordinatorComponent::HandleAggregationTimeout()
{
	if (!bLLMInputOpen || !Aggregator || Aggregator->IsEmpty() || TTSComponent == nullptr) return;
	const FString Text = Aggregator->Flush();
	if (!Text.IsEmpty() && !TTSComponent->QueueTextSegment(Text)) CancelSpeech();
}

void ULLMTTSSpeechCoordinatorComponent::SubmitReady(const TArray<FString>& Segments)
{
	for (const FString& Segment : Segments)
	{
		if (!Segment.IsEmpty() && !TTSComponent->QueueTextSegment(Segment))
		{
			CancelSpeech();
			return;
		}
	}
}

void ULLMTTSSpeechCoordinatorComponent::FlushAndFinish()
{
	if (!Aggregator || !bSpeechTurnStarted || TTSComponent == nullptr)
	{
		return;
	}
	if (GetWorld() != nullptr) GetWorld()->GetTimerManager().ClearTimer(AggregationTimer);
	const FString Tail = Aggregator->Flush();
	if (!Tail.IsEmpty() && !TTSComponent->QueueTextSegment(Tail))
	{
		CancelSpeech();
		return;
	}
	TTSComponent->FinishSpeechTurn();
	bSpeechTurnStarted = false;
	bLLMInputOpen = false;
}

void ULLMTTSSpeechCoordinatorComponent::HandleTurnCompleted(const FString& FullText, const FString& FinishReason)
{
	FlushAndFinish();
}

void ULLMTTSSpeechCoordinatorComponent::HandleTurnInterrupted(const FString& PartialResponse)
{
	if (bLLMInputOpen) CancelSpeech();
}

void ULLMTTSSpeechCoordinatorComponent::HandleConversationError(const FLLMRequestError& Error)
{
	if (bLLMInputOpen) CancelSpeech();
}

void ULLMTTSSpeechCoordinatorComponent::CancelSpeech()
{
	if (GetWorld() != nullptr) GetWorld()->GetTimerManager().ClearTimer(AggregationTimer);
	if (Aggregator) Aggregator->Reset();
	if (TTSComponent != nullptr) TTSComponent->CancelSpeechTurn();
	bSpeechTurnStarted = false;
	bLLMInputOpen = false;
}

void ULLMTTSSpeechCoordinatorComponent::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
	CancelSpeech();
	UnbindComponents();
	Super::EndPlay(EndPlayReason);
}
