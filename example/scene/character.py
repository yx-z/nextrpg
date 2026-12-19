from example.scene.scene_common import IMG_DIR
from nextrpg import (
    ORIGIN,
    Coordinate,
    Drawing,
    Padding,
    PlayerSpec,
    Rect,
    RpgMakerCharacterDrawing,
)

# RPG Maker sheets are 3 columns x 4 rows; our sprite cells have transparent
# margins that are trimmed so collision boxes hug the visible character.
CHARACTER_TRIM = Padding(top=20, right=10, bottom=0, left=10)


def create_character_drawing(file: str) -> RpgMakerCharacterDrawing:
    return RpgMakerCharacterDrawing(
        IMG_DIR / "characters" / file, trim=CHARACTER_TRIM
    )


def create_player(coordinate_override: Coordinate | None = None) -> PlayerSpec:
    avatar_drawing = Drawing(IMG_DIR / "faces" / "PixelFantasy-Reid1.png")
    # The face sheet is 4 columns x 2 rows of 144x144 portraits; use the first.
    avatar = avatar_drawing.crop(Rect(0, 0, 144, 144))
    return PlayerSpec(
        unique_name="Reid",
        character_drawing=create_character_drawing("$PixelFantasy_1-Reid.png"),
        avatar=avatar,
        coordinate_override=coordinate_override,
    )


def create_player_placeholder() -> PlayerSpec:
    return create_player(ORIGIN)
