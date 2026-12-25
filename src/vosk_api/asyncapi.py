from __future__ import annotations


def asyncapi_document(
    *, min_sample_rate: int, max_sample_rate: int, max_frame_bytes: int
) -> dict[str, object]:
    word_schema = {
        "type": "object",
        "required": ["word", "start", "end", "confidence"],
        "properties": {
            "word": {"type": "string"},
            "start": {"type": "number", "minimum": 0},
            "end": {"type": "number", "minimum": 0},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
    }
    return {
        "asyncapi": "3.0.0",
        "info": {
            "title": "Applied Poetics Live Transcription API",
            "version": "0.2.0",
            "description": (
                "Bidirectional live transcription. Clients send raw audio chunks "
                "and receive JSON recognition results. Audio and transcripts are "
                "processed ephemerally."
            ),
        },
        "servers": {
            "production": {
                "host": "vosk.appliedpoetics.org",
                "protocol": "wss",
            }
        },
        "channels": {
            "transcriptionStream": {
                "address": "/v1/transcriptions/stream",
                "description": (
                    "Wait for ready before sending audio. Send binary frames of "
                    "complete mono, signed 16-bit little-endian PCM samples. Do "
                    "not include a WAV header. Send the text frame eof after all "
                    "audio; the server emits one last final message and closes "
                    "normally. Partial text is replaceable; append final segments."
                ),
                "bindings": {
                    "ws": {
                        "query": {
                            "type": "object",
                            "properties": {
                                "sample_rate": {
                                    "type": "integer",
                                    "minimum": min_sample_rate,
                                    "maximum": max_sample_rate,
                                    "default": 16000,
                                }
                            },
                        },
                        "headers": {
                            "type": "object",
                            "properties": {
                                "X-API-Key": {
                                    "type": "string",
                                    "description": (
                                        "Required only when the service is configured "
                                        "with VOSK_API_KEY."
                                    ),
                                }
                            },
                        },
                    }
                },
                "messages": {
                    "audioChunk": {
                        "summary": "A chunk of raw PCM audio",
                        "contentType": "application/octet-stream",
                        "payload": {
                            "type": "string",
                            "format": "binary",
                            "description": (
                                "An even number of bytes, at most "
                                f"{max_frame_bytes} bytes per WebSocket frame."
                            ),
                        },
                    },
                    "endOfStream": {
                        "summary": "Finish audio input and flush the recognizer",
                        "contentType": "text/plain",
                        "payload": {"type": "string", "const": "eof"},
                    },
                    "ready": {
                        "summary": "The recognition session is ready",
                        "payload": {
                            "type": "object",
                            "required": [
                                "type",
                                "sample_rate",
                                "encoding",
                                "channels",
                            ],
                            "properties": {
                                "type": {"const": "ready"},
                                "sample_rate": {"type": "integer"},
                                "encoding": {"const": "pcm_s16le"},
                                "channels": {"const": 1},
                            },
                        },
                    },
                    "partial": {
                        "summary": "A replaceable in-progress transcription",
                        "payload": {
                            "type": "object",
                            "required": ["type", "text"],
                            "properties": {
                                "type": {"const": "partial"},
                                "text": {"type": "string"},
                            },
                        },
                    },
                    "final": {
                        "summary": "A finalized transcription segment",
                        "payload": {
                            "type": "object",
                            "required": ["type", "text", "words"],
                            "properties": {
                                "type": {"const": "final"},
                                "text": {"type": "string"},
                                "words": {
                                    "type": "array",
                                    "items": word_schema,
                                },
                            },
                        },
                    },
                    "error": {
                        "summary": "A fatal stream error",
                        "description": (
                            "The server closes after this message. Close codes include "
                            "1003 for unsupported data, 1008 for policy or timeout "
                            "violations, 1009 for size limits, and 1013 for capacity."
                        ),
                        "payload": {
                            "type": "object",
                            "required": ["type", "detail"],
                            "properties": {
                                "type": {"const": "error"},
                                "detail": {"type": "string"},
                            },
                        },
                    },
                },
            }
        },
        "operations": {
            "receiveAudio": {
                "action": "receive",
                "channel": {"$ref": "#/channels/transcriptionStream"},
                "messages": [
                    {"$ref": "#/channels/transcriptionStream/messages/audioChunk"},
                    {"$ref": "#/channels/transcriptionStream/messages/endOfStream"},
                ],
            },
            "sendResults": {
                "action": "send",
                "channel": {"$ref": "#/channels/transcriptionStream"},
                "messages": [
                    {"$ref": "#/channels/transcriptionStream/messages/ready"},
                    {"$ref": "#/channels/transcriptionStream/messages/partial"},
                    {"$ref": "#/channels/transcriptionStream/messages/final"},
                    {"$ref": "#/channels/transcriptionStream/messages/error"},
                ],
            },
        },
    }
