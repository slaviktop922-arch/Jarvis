# Jarvis Offline AI — PocketPal integration plan

## Goal

Add a first-class Offline AI mode to Jarvis. Users can discover, download, manage, select, and run compatible on-device language models without a network connection after the model has been downloaded.

This work is inspired by the open-source PocketPal AI project (MIT): https://github.com/a-ghorbani/pocketpal-ai. Jarvis will integrate compatible ideas and interfaces, not copy PocketPal's React Native application wholesale.

## Current Jarvis baseline

- The desktop Tauri application already has an Ollama inference source, model pull/delete commands, model discovery, and a model picker catalogue.
- The Android application is a Java WebView shell. It currently sends chat requests to the configured Jarvis API server; it does not embed an on-device GGUF inference engine.
- Therefore, desktop Ollama support is not sufficient to claim that Android works offline. Android needs a native llama.cpp runtime and a secure bridge from the WebView UI.

## Product behavior

1. Add an explicit Online / Offline mode selector. Online remains the default and existing cloud providers keep working unchanged.
2. Add an Offline section under the existing model picker / Other models catalogue.
3. Discover compatible GGUF models from Hugging Face Hub using its public model API. Do not attempt to ship a static list of every model hosted by PocketPal or Hugging Face: the catalogue is dynamic and much larger than an APK.
4. Provide curated, clearly labelled model-family shortcuts for Gemma, Qwen, Phi, Llama, and other compatible GGUF models, while allowing search across the wider GGUF catalogue.
5. Show repository, model card, quantization/file name, exact file size, license, download source, and device suitability before download. Hide gated files unless the user supplies a Hugging Face token.
6. Download only after an explicit user action. Show progress, speed, remaining time, pause/cancel where supported, and resume support. Verify final byte count and GGUF magic before marking a file ready.
7. Store models in app-private persistent storage, preserve them across app updates, and provide explicit delete controls.
8. Keep inference local once Offline mode is selected. Do not silently fall back to cloud if a local model fails; explain the failure and ask before switching online.
9. Never send prompts, conversation contents, or local model files to Hugging Face. Only model metadata and model-file requests go to the selected download host.
10. Warn about storage and memory requirements. Do not auto-download a model at startup.

## Runtime architecture

### Android

- Build a native Android llama.cpp runtime with the Android NDK for supported ABIs.
- Add a narrow Java/JNI interface for model load/unload, generation, cancellation, and runtime status.
- Expose only validated operations to the local WebView origin through the existing JarvizAndroid bridge.
- Keep model files in app-private storage; do not request broad storage access.
- Start with CPU inference as the compatibility baseline. Add GPU acceleration only after device-specific validation and a safe fallback path.
- Run model inference off the UI thread and stream tokens to the WebView without blocking Android's main thread.

### Desktop

- Reuse the existing Ollama lifecycle and model management. Treat installed Ollama models as the desktop offline inventory.
- Preserve the current Tauri commands and setup/rollback semantics.
- A direct GGUF runtime can be considered later; it is not required to make the existing desktop offline source useful.

### Shared frontend

- Keep the existing model picker and catalogue. Add an Offline tab rather than replacing the cloud and installed-model tabs.
- Add a platform capability adapter so the UI only offers local runtimes actually available on that platform.
- Persist the selected inference mode and model using the existing account-scoped settings conventions.
- Route chat generation to the selected local runtime only when Offline mode is active.
- Add tests for mode persistence, no-cloud-fallback behavior, download validation, selection, and runtime-unavailable states.

## PocketPal capabilities to adapt

- GGUF discovery and file selection from Hugging Face.
- llama.cpp-based on-device inference.
- Explicit model load/unload and device-memory checks.
- Download progress, cancellation, and integrity validation.
- Model metadata and quantization selection.
- Optional future phase: on-device Whisper speech recognition and ONNX-based speech synthesis.

PocketPal uses llama.rn, whisper.rn, and ONNX Runtime through React Native native modules. Those React Native bridges cannot be dropped directly into Jarvis's Tauri/WebView Android shell; Jarvis needs its own Android JNI bridge or a compatible standalone native library.

## Model catalogue policy

The term “all PocketPal models” means the same broad model ecosystem and discoverability, not a hard-coded promise that every Hugging Face repository can run on every phone. A model is shown as installable only when:
- it has a compatible GGUF file;
- the file can be downloaded from an allowed HTTPS source;
- the license and access requirements are visible;
- the device has enough free storage; and
- the runtime reports that the model architecture is supported.

The app must distinguish “downloadable” from “runnable on this device”.

## Delivery and validation sequence

1. Add shared model-catalogue and offline-mode UI with platform capability gating.
2. Add Android private model download, progress, cancellation, and GGUF validation.
3. Add and compile the Android llama.cpp JNI runtime.
4. Connect chat streaming to the local runtime and enforce no-cloud-fallback in Offline mode.
5. Add tests and build the Android APK in GitHub Actions.
6. Test on a physical Android device, including airplane mode after model download.
7. Keep all work on feature/jarvis-offline-ai-pocketpal; do not merge to main until checks and device validation pass.

## Acceptance criteria

- A user can select Offline mode and see downloaded local models.
- A user can search the GGUF catalogue and inspect exact file sizes before downloading.
- A downloaded model survives app restart and can be selected without internet.
- Chat requests in Offline mode are handled on-device; network disconnection does not trigger a cloud request.
- Download interruption or insufficient storage produces a clear recoverable error.
- Unsupported models/devices are labelled accurately rather than appearing ready.
- Existing Online mode, cloud providers, conversations, and settings continue to work.