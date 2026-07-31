#include "StreamingTTSTextAggregator.h"

namespace
{
	int32 ScalarCount(const FString& Text)
	{
		int32 Count = 0;
		for (int32 Index = 0; Index < Text.Len(); ++Index, ++Count)
		{
			if (StringConv::IsHighSurrogate(Text[Index]) && Index + 1 < Text.Len() && StringConv::IsLowSurrogate(Text[Index + 1])) ++Index;
		}
		return Count;
	}

	int32 CodeUnitIndexForScalars(const FString& Text, const int32 Scalars)
	{
		int32 Count = 0;
		int32 Index = 0;
		while (Index < Text.Len() && Count < Scalars)
		{
			if (StringConv::IsHighSurrogate(Text[Index]) && Index + 1 < Text.Len() && StringConv::IsLowSurrogate(Text[Index + 1])) ++Index;
			++Index;
			++Count;
		}
		return Index;
	}
}

FStreamingTTSTextAggregator::FStreamingTTSTextAggregator(const int32 InMinimumReadableCharacters, const int32 InMaximumSegmentCharacters)
	: MinimumReadableCharacters(FMath::Max(1, InMinimumReadableCharacters))
	, MaximumSegmentCharacters(FMath::Max(MinimumReadableCharacters, InMaximumSegmentCharacters))
{
}

TArray<FString> FStreamingTTSTextAggregator::Push(const FString& Fragment)
{
	TArray<FString> Ready;
	if (Fragment.TrimStartAndEnd().IsEmpty())
	{
		return Ready;
	}
	if (!Buffer.IsEmpty() && ScalarCount(Buffer) + ScalarCount(Fragment) > MaximumSegmentCharacters)
	{
		Ready.Add(Flush());
	}
	Buffer += Fragment;
	while (ScalarCount(Buffer) > MaximumSegmentCharacters)
	{
		const int32 SplitIndex = CodeUnitIndexForScalars(Buffer, MaximumSegmentCharacters);
		Ready.Add(Buffer.Left(SplitIndex));
		Buffer.RightChopInline(SplitIndex, EAllowShrinking::No);
	}
	const int32 PreferredSegmentCharacters = FMath::Min(MaximumSegmentCharacters, FMath::Max(MinimumReadableCharacters, MinimumReadableCharacters * 3));
	const int32 BufferScalars = ScalarCount(Buffer);
	if (EndsAtReadableBoundary() || BufferScalars >= PreferredSegmentCharacters)
	{
		Ready.Add(Flush());
	}
	return Ready;
}

FString FStreamingTTSTextAggregator::Flush()
{
	FString Result = MoveTemp(Buffer);
	Buffer.Reset();
	return Result.TrimStartAndEnd();
}

bool FStreamingTTSTextAggregator::EndsAtReadableBoundary() const
{
	if (Buffer.IsEmpty())
	{
		return false;
	}
	const TCHAR Last = Buffer[Buffer.Len() - 1];
	return Last == TEXT('。') || Last == TEXT('！') || Last == TEXT('？') || Last == TEXT('!') || Last == TEXT('?') || Last == TEXT('\n');
}
