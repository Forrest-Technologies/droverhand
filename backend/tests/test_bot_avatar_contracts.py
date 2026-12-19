from __future__ import annotations

from drover.bots.contracts import BotAvatarBody


def test_sprite_frame_accepts_float_offsets_and_rotation_degrees() -> None:
    body = BotAvatarBody.model_validate(
        {
            "emoji": None,
            "fileId": None,
            "sheetFileId": None,
            "liveFace": False,
            "sheet": {
                "frameWidth": 256,
                "frameHeight": 256,
                "states": {
                    "Waiting": [
                        {"frame": 0, "milliseconds": 180, "x": 0, "y": 0.05, "turn": 0, "zoom": 1},
                        {"frame": 1, "milliseconds": 180, "x": -0.01, "y": 0.05, "turn": 2.5},
                    ],
                    "Thinking": [
                        {"frame": 0, "milliseconds": 220, "x": 0.004, "y": 0.046, "turn": -1.8},
                    ],
                },
            },
        }
    )

    assert body.sheet is not None
    waiting = body.sheet.states["Waiting"]
    assert waiting[0].y == 0.05
    assert waiting[0].turn == 0
    assert waiting[1].x == -0.01
    assert waiting[1].turn == 2.5
    assert waiting[1].zoom == 1.0
    assert body.sheet.states["Thinking"][0].turn == -1.8
