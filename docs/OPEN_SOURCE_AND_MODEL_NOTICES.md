# Open source and bundled model notes

## OpenJarvis inspiration

Pakman's selectable Everyday, Research, and Code Builder profiles are an original implementation inspired by OpenJarvis's named agent presets and its separation of on-demand and scheduled agent behaviors. Pakman does not copy OpenJarvis source files. The upstream project is [open-jarvis/OpenJarvis](https://github.com/open-jarvis/OpenJarvis), licensed under Apache-2.0.

## Offline speech recognition model

The Windows installer bundles [Systran/faster-distil-whisper-small.en](https://huggingface.co/Systran/faster-distil-whisper-small.en), a 336 MB CTranslate2 English speech-recognition model distributed under MIT. It is based on [distil-whisper/distil-small.en](https://huggingface.co/distil-whisper/distil-small.en), which inherits the MIT license from OpenAI Whisper. The applicable license is included in the installer at `licenses/Whisper-MIT.txt`.
