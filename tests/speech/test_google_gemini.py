from __future__ import annotations

import io
import wave
from types import SimpleNamespace

import pytest

from openjarvis.speech import google_gemini


class _FakeTypes:
    class Part:
        @staticmethod
        def from_bytes(**kwargs):
            return SimpleNamespace(**kwargs)

    @staticmethod
    def GenerateContentConfig(**kwargs):
        return SimpleNamespace(**kwargs)

    @staticmethod
    def SpeechConfig(**kwargs):
        return SimpleNamespace(**kwargs)

    @staticmethod
    def VoiceConfig(**kwargs):
        return SimpleNamespace(**kwargs)

    @staticmethod
    def PrebuiltVoiceConfig(**kwargs):
        return SimpleNamespace(**kwargs)


class _FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.models = self

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def _install_fake_sdk(monkeypatch, response):
    client = _FakeClient(response)
    monkeypatch.setattr(
        google_gemini, "genai", SimpleNamespace(Client=lambda **_: client)
    )
    monkeypatch.setattr(google_gemini, "types", _FakeTypes)
    return client


def test_gemini_stt_uses_existing_key_and_transcribes_audio(monkeypatch):
    client = _install_fake_sdk(monkeypatch, SimpleNamespace(text="  hello there  "))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    backend = google_gemini.GeminiSpeechBackend()

    result = backend.transcribe(
        b"audio",
        format="webm",
        language="en",
        hotwords="Jarvis",
    )

    assert backend.health()
    assert result.text == "hello there"
    call = client.calls[0]
    assert call["model"] == "gemini-3.5-flash-lite"
    assert call["contents"][0].mime_type == "audio/webm"
    assert call["contents"][0].data == b"audio"
    assert "language is en" in call["contents"][1]
    assert "Jarvis" in call["contents"][1]


def test_gemini_tts_wraps_pcm_audio_in_wav(monkeypatch):
    client = _install_fake_sdk(
        monkeypatch,
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=SimpleNamespace(
                        parts=[
                            SimpleNamespace(
                                inline_data=SimpleNamespace(
                                    data=b"\x00\x00" * 20,
                                    mime_type="audio/L16;rate=24000",
                                )
                            )
                        ]
                    )
                )
            ]
        ),
    )
    backend = google_gemini.GeminiTTSBackend(api_key="test-key")

    result = backend.synthesize("Hello", voice_id="Kore", output_format="wav")

    with wave.open(io.BytesIO(result.audio), "rb") as audio:
        assert audio.getframerate() == 24000
        assert audio.getnchannels() == 1
        assert audio.getsampwidth() == 2
        assert audio.getnframes() == 20
    assert result.format == "wav"
    assert result.voice_id == "Kore"
    assert client.calls[0]["model"] == "gemini-2.5-flash-preview-tts"
    assert client.calls[0]["config"].response_modalities == ["AUDIO"]


def test_gemini_tts_rejects_non_wav_output(monkeypatch):
    client = _install_fake_sdk(monkeypatch, SimpleNamespace())
    backend = google_gemini.GeminiTTSBackend(api_key="test-key")

    with pytest.raises(ValueError, match="WAV output only"):
        backend.synthesize("Hello", output_format="mp3")

    assert not client.calls


def test_gemini_tts_defaults_to_male_charon_voice(monkeypatch):
    client = _install_fake_sdk(
        monkeypatch,
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=SimpleNamespace(
                        parts=[
                            SimpleNamespace(
                                inline_data=SimpleNamespace(
                                    data=b"\x00\x00" * 20,
                                    mime_type="audio/L16;rate=24000",
                                )
                            )
                        ]
                    )
                )
            ]
        ),
    )
    backend = google_gemini.GeminiTTSBackend(api_key="test-key")

    result = backend.synthesize("Привет", output_format="wav")

    assert result.voice_id == "Charon"
    assert (
        client.calls[0][
            "config"
        ].speech_config.voice_config.prebuilt_voice_config.voice_name
        == "Charon"
    )


def test_gemini_backend_is_unavailable_without_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    assert not google_gemini.GeminiSpeechBackend().health()
    assert not google_gemini.GeminiTTSBackend().health()
