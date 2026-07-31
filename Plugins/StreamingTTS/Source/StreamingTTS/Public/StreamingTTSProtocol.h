#pragma once

#include "CoreMinimal.h"

namespace StreamingTTSProtocol
{
	constexpr uint16 Version = 1;
	constexpr int32 HeaderSize = 36;
	constexpr uint16 FlagBegin = 1;
	constexpr uint16 FlagEnd = 2;
	constexpr uint32 SampleRate = 24000;
	constexpr uint16 Channels = 1;
	constexpr uint16 BitsPerSample = 16;
	constexpr uint32 MaxPayloadBytes = 1024 * 1024;
}

struct STREAMINGTTS_API FStreamingTTSAudioFrame
{
	uint16 Flags = 0;
	uint64 GenerationId = 0;
	uint32 SegmentId = 0;
	uint32 ChunkId = 0;
	TArray<uint8> PcmBytes;

	bool IsBegin() const { return (Flags & StreamingTTSProtocol::FlagBegin) != 0; }
	bool IsEnd() const { return (Flags & StreamingTTSProtocol::FlagEnd) != 0; }
};

class STREAMINGTTS_API FStreamingTTSProtocol
{
public:
	static bool ParseAudioFrame(const void* Data, int64 Size, FStreamingTTSAudioFrame& OutFrame, FString& OutError);
	static TArray<uint8> BuildAudioFrame(uint64 GenerationId, uint32 SegmentId, uint32 ChunkId, uint16 Flags, TConstArrayView<uint8> PcmBytes);
};
