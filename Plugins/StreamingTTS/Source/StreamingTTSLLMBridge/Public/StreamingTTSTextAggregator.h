#pragma once

#include "CoreMinimal.h"

class STREAMINGTTSLLMBRIDGE_API FStreamingTTSTextAggregator
{
public:
	FStreamingTTSTextAggregator(int32 InMinimumReadableCharacters = 8, int32 InMaximumSegmentCharacters = 60);

	TArray<FString> Push(const FString& Fragment);
	FString Flush();
	void Reset() { Buffer.Reset(); }
	bool IsEmpty() const { return Buffer.IsEmpty(); }

private:
	bool EndsAtReadableBoundary() const;
	int32 MinimumReadableCharacters;
	int32 MaximumSegmentCharacters;
	FString Buffer;
};
