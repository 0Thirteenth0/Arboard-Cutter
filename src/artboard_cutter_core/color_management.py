from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageCms

ICC_MODES = ("Off", "Convert", "Embed only")
RENDERING_INTENTS = (
    "Perceptual",
    "Relative Colorimetric",
    "Saturation",
    "Absolute Colorimetric",
)

_INTENT_VALUES = {
    "Perceptual": ImageCms.Intent.PERCEPTUAL,
    "Relative Colorimetric": ImageCms.Intent.RELATIVE_COLORIMETRIC,
    "Saturation": ImageCms.Intent.SATURATION,
    "Absolute Colorimetric": ImageCms.Intent.ABSOLUTE_COLORIMETRIC,
}


@dataclass
class PreparedColorManagement:
    mode: str
    output_mode: str
    profile_bytes: bytes | None = None
    profile_name: str = ""
    input_profile_name: str = "sRGB working space"
    transform: object | None = None
    input_mode: str = "RGB"

    @property
    def render_mode(self) -> str:
        return self.input_mode if self.transform is not None else self.output_mode

    def apply(self, image: Image.Image) -> Image.Image:
        if self.transform is None:
            if image.mode != self.output_mode:
                return image.convert(self.output_mode)
            return image
        if image.mode != self.input_mode:
            raise ValueError(f"Expected {self.input_mode} samples for the ICC transform, got {image.mode}.")
        return ImageCms.applyTransform(image, self.transform)


def normalize_icc_mode(value: str) -> str:
    text = str(value or "Off").strip().casefold()
    if text == "convert":
        return "Convert"
    if text in {"embed", "embed only", "assign"}:
        return "Embed only"
    return "Off"


def normalize_rendering_intent(value: str) -> str:
    text = str(value or "Perceptual").strip().casefold()
    for intent in RENDERING_INTENTS:
        if text == intent.casefold():
            return intent
    return "Perceptual"


def _profile_details(profile) -> tuple[str, str]:
    cms_profile = getattr(profile, "profile", profile)
    color_space = str(getattr(cms_profile, "xcolor_space", "")).strip().upper()
    try:
        name = ImageCms.getProfileName(profile).strip()
    except ImageCms.PyCMSError:
        name = "ICC profile"
    return name, color_space


def read_output_profile(output_profile_path: str, output_mode: str, *, icc_profile_bytes: bytes | None = None):
    """Read and validate an output profile or open an immutable preflight snapshot."""
    profile_path = Path(output_profile_path).expanduser()
    if icc_profile_bytes is None and (not output_profile_path.strip() or not profile_path.is_file()):
        raise ValueError("Choose a valid output ICC profile, or set ICC Handling to Off.")
    try:
        data = profile_path.read_bytes() if icc_profile_bytes is None else icc_profile_bytes
        profile = ImageCms.ImageCmsProfile(BytesIO(data))
    except Exception as exc:
        raise ValueError(f"Could not open output ICC profile: {profile_path}") from exc
    name, space = _profile_details(profile)
    if space != output_mode:
        raise ValueError(
            f"The selected ICC profile is {space or 'an unknown color space'}, "
            f"but Color Mode is {output_mode}."
        )
    return data, profile, name


def prepare_color_management(
    *,
    raw_rgb_icc: bytes | None = None,
    raw_cmyk_icc: bytes | None = None,
    raw_gray_icc: bytes | None = None,
    color_mode: str,
    icc_mode: str,
    output_profile_path: str,
    rendering_intent: str,
    icc_profile_bytes: bytes | None = None,
) -> PreparedColorManagement:
    mode = normalize_icc_mode(icc_mode)
    output_mode = "CMYK" if str(color_mode).upper() == "CMYK" else "RGB"
    if mode == "Off":
        return PreparedColorManagement(mode=mode, output_mode=output_mode)

    output_bytes, output_profile, output_name = read_output_profile(
        output_profile_path, output_mode, icc_profile_bytes=icc_profile_bytes
    )

    prepared = PreparedColorManagement(
        mode=mode,
        output_mode=output_mode,
        profile_bytes=output_bytes,
        profile_name=output_name,
    )
    if mode == "Embed only":
        return prepared
    return _prepare_transform(prepared, output_profile, raw_rgb_icc, raw_cmyk_icc, raw_gray_icc, rendering_intent)


def prepare_display_transform(
    raw_rgb_icc: bytes | None, raw_cmyk_icc: bytes | None, raw_gray_icc: bytes | None = None,
) -> PreparedColorManagement:
    """Render native profiled TIFF samples in the same RGB working space as preview."""
    return _prepare_transform(
        PreparedColorManagement(mode="Off", output_mode="RGB", profile_name="sRGB"),
        ImageCms.createProfile("sRGB"), raw_rgb_icc, raw_cmyk_icc, raw_gray_icc, "Perceptual",
    )


def _prepare_transform(
    prepared: PreparedColorManagement, output_profile, raw_rgb_icc, raw_cmyk_icc, raw_gray_icc, rendering_intent,
) -> PreparedColorManagement:

    # MuPDF has already applied profiles when rendering to csRGB. For the
    # native TIFF reader, request samples in the embedded profile's own space.
    source_icc = raw_rgb_icc
    if raw_cmyk_icc is not None:
        source_icc = raw_cmyk_icc
        prepared.input_mode = "CMYK"
    elif raw_gray_icc is not None:
        source_icc = raw_gray_icc
        prepared.input_mode = "L"
    if source_icc is not None:
        try:
            input_profile = ImageCms.ImageCmsProfile(BytesIO(source_icc))
            prepared.input_profile_name, input_space = _profile_details(input_profile)
        except Exception as exc:
            raise ValueError("Could not read the embedded image color profile.") from exc
        source_space = "GRAY" if prepared.input_mode == "L" else prepared.input_mode
        if input_space != source_space:
            raise ValueError(f"The embedded image profile does not match its {source_space} samples.")
    else:
        input_profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))

    intent_name = normalize_rendering_intent(rendering_intent)
    try:
        prepared.transform = ImageCms.buildTransformFromOpenProfiles(
            input_profile,
            output_profile,
            prepared.input_mode,
            prepared.output_mode,
            renderingIntent=_INTENT_VALUES[intent_name],
        )
    except Exception as exc:
        raise ValueError(
            f"Could not build the ICC conversion from {prepared.input_profile_name} to {prepared.profile_name}."
        ) from exc
    return prepared
