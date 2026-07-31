#include "StreamingTTSProtocol.h"

namespace
{
	uint16 ReadU16(const uint8* Bytes) { return static_cast<uint16>(Bytes[0]) | (static_cast<uint16>(Bytes[1]) << 8); }
	uint32 ReadU32(const uint8* Bytes) { return static_cast<uint32>(Bytes[0]) | (static_cast<uint32>(Bytes[1]) << 8) | (static_cast<uint32>(Bytes[2]) << 16) | (static_cast<uint32>(Bytes[3]) << 24); }
	uint64 ReadU64(const uint8* Bytes) { return static_cast<uint64>(ReadU32(Bytes)) | (static_cast<uint64>(ReadU32(Bytes + 4)) << 32); }
	void WriteU16(uint8* Bytes, uint16 Value) { Bytes[0] = static_cast<uint8>(Value); Bytes[1] = static_cast<uint8>(Value >> 8); }
	void WriteU32(uint8* Bytes, uint32 Value) { for (int32 Index = 0; Index < 4; ++Index) Bytes[Index] = static_cast<uint8>(Value >> (Index * 8)); }
	void WriteU64(uint8* Bytes, uint64 Value) { WriteU32(Bytes, static_cast<uint32>(Value)); WriteU32(Bytes + 4, static_cast<uint32>(Value >> 32)); }
}

bool FStreamingTTSProtocol::ParseAudioFrame(const void* Data, const int64 Size, FStreamingTTSAudioFrame& OutFrame, FString& OutError)
{
	OutFrame = {};
	if (Data == nullptr || Size < StreamingTTSProtocol::HeaderSize)
	{
		OutError = TEXT("TTS binary frame is shorter than the 36-byte header.");
		return false;
	}
	const uint8* Bytes = static_cast<const uint8*>(Data);
	if (FMemory::Memcmp(Bytes, "TTS1", 4) != 0)
	{
		OutError = TEXT("TTS binary frame has invalid magic.");
		return false;
	}
	if (ReadU16(Bytes + 4) != StreamingTTSProtocol::Version)
	{
		OutError = TEXT("Unsupported TTS binary protocol version.");
		return false;
	}
	const uint16 Flags = ReadU16(Bytes + 6);
	if ((Flags & ~(StreamingTTSProtocol::FlagBegin | StreamingTTSProtocol::FlagEnd)) != 0)
	{
		OutError = TEXT("TTS binary frame contains unsupported flags.");
		return false;
	}
	if (ReadU32(Bytes + 24) != StreamingTTSProtocol::SampleRate || ReadU16(Bytes + 28) != StreamingTTSProtocol::Channels || ReadU16(Bytes + 30) != StreamingTTSProtocol::BitsPerSample)
	{
		OutError = TEXT("TTS audio format must be 24000 Hz mono PCM16.");
		return false;
	}
	const uint32 PayloadSize = ReadU32(Bytes + 32);
	if (PayloadSize == 0 || PayloadSize > StreamingTTSProtocol::MaxPayloadBytes || Size - StreamingTTSProtocol::HeaderSize != static_cast<int64>(PayloadSize) || (PayloadSize % 2) != 0)
	{
		OutError = TEXT("TTS PCM payload length is invalid.");
		return false;
	}
	OutFrame.Flags = Flags;
	OutFrame.GenerationId = ReadU64(Bytes + 8);
	OutFrame.SegmentId = ReadU32(Bytes + 16);
	OutFrame.ChunkId = ReadU32(Bytes + 20);
	if ((OutFrame.ChunkId == 0 && (Flags & StreamingTTSProtocol::FlagBegin) == 0) || (OutFrame.ChunkId != 0 && (Flags & StreamingTTSProtocol::FlagBegin) != 0))
	{
		OutError = TEXT("TTS begin flag does not match chunk_id.");
		OutFrame = {};
		return false;
	}
	OutFrame.PcmBytes.Append(Bytes + StreamingTTSProtocol::HeaderSize, PayloadSize);
	OutError.Reset();
	return true;
}

TArray<uint8> FStreamingTTSProtocol::BuildAudioFrame(const uint64 GenerationId, const uint32 SegmentId, const uint32 ChunkId, const uint16 Flags, const TConstArrayView<uint8> PcmBytes)
{
	TArray<uint8> Result;
	if (PcmBytes.Num() > static_cast<int32>(StreamingTTSProtocol::MaxPayloadBytes) || (PcmBytes.Num() % 2) != 0)
	{
		return Result;
	}
	Result.SetNumZeroed(StreamingTTSProtocol::HeaderSize + PcmBytes.Num());
	FMemory::Memcpy(Result.GetData(), "TTS1", 4);
	WriteU16(Result.GetData() + 4, StreamingTTSProtocol::Version);
	WriteU16(Result.GetData() + 6, Flags);
	WriteU64(Result.GetData() + 8, GenerationId);
	WriteU32(Result.GetData() + 16, SegmentId);
	WriteU32(Result.GetData() + 20, ChunkId);
	WriteU32(Result.GetData() + 24, StreamingTTSProtocol::SampleRate);
	WriteU16(Result.GetData() + 28, StreamingTTSProtocol::Channels);
	WriteU16(Result.GetData() + 30, StreamingTTSProtocol::BitsPerSample);
	WriteU32(Result.GetData() + 32, PcmBytes.Num());
	if (!PcmBytes.IsEmpty()) FMemory::Memcpy(Result.GetData() + StreamingTTSProtocol::HeaderSize, PcmBytes.GetData(), PcmBytes.Num());
	return Result;
}
