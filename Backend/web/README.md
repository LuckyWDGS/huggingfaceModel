# Qwen TTS Web Console

Vue 3 + TypeScript + Vite frontend for the local Qwen TTS FastAPI service.

## Directory layout

- `src/app/`: shared application data/state entry points.
- `src/api/`: HTTP API contracts and client facade.
- `src/audio/`: browser audio playback facade.
- `src/components/`: reusable dialogs and state surfaces.
- `src/layouts/`: desktop/mobile application shell.
- `src/features/`: overview, voice library, workbench, streaming debugger, and API/UE guide.
- `tests/`: deterministic API and WebSocket binary protocol tests.
- `dist/`: production build output (generated).

## Commands

```powershell
npm install
npm run dev
npm run typecheck
npm test
npm run build
```

The development server proxies `/health` and `/v1` to `http://127.0.0.1:8765`.
The production build uses same-origin URLs and is intended to be served by FastAPI.

No reference audio, reference transcript, API key, voice prompt, or generated audio is persisted in browser storage.
