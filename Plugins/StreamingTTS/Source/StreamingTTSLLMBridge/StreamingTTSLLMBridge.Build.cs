using UnrealBuildTool;

public class StreamingTTSLLMBridge : ModuleRules
{
    public StreamingTTSLLMBridge(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "StreamingTTS", "MultiProviderLLM" });
    }
}
