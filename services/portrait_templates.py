"""Portrait templates (N3_PLAN.md S-1, D-2, D-3; REQUIREMENTS.md R-13): how a project's portraits look.

A template is a **style** (the brief's preset: medium, aesthetic, lighting, detail, palette, camera
language, a default setting and clothing) and a **model** (which ComfyUI graph and checkpoint, its size and
sampler settings). A project keeps up to MAX_PER_PROJECT, each with a revision, and one is its default;
with none, the built-in `cinematic_aristocratic_fantasy` (the style brief's section 3) is used. The built-in
can be copied, never changed.

    {"schema": "npc_maker.portrait_template", "version": 1, "name": "Harbour noir",
     "style": {"medium": "...", "aesthetic": ["..."], "lighting": [...], "detail": [...], "palette": [...],
               "camera": {"lens": "85mm", "aperture": "f/2.0", "composition": "head-and-shoulders",
                          "pose": "three-quarter portrait"},
               "default_setting": "...", "default_clothing": "..."},
     "model": {"family": "sdxl", "checkpoint": "juggernautXL_ragnarokBy.safetensors", "width": 896,
               "height": 1152, "steps": 30, "sampler": "dpmpp_2m", "scheduler": "karras", "cfg": 6.0,
               "negative": "..."}}

`check` is what npc_maker applies; `openapi/portrait_template.v1.schema.json` says the same for clients,
and a test keeps the two in step.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Optional

SCHEMA = "npc_maker.portrait_template"
VERSION = 1
MAX_PER_PROJECT = 20
NAME_MAX = 60
TEXT_MAX = 300
LIST_MAX, ITEM_MAX = 12, 80
NEGATIVE_MAX = 1500
SIZE_MIN, SIZE_MAX, SIZE_STEP = 512, 1536, 64
STEPS_MAX = 60
CFG_MAX = 20.0
FAMILIES = ("sdxl", "zimage", "flux2")
SAMPLERS = ("euler", "euler_ancestral", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_sde", "res_multistep")
SCHEDULERS = ("normal", "karras", "simple", "sgm_uniform", "exponential", "beta")
PRESET_ID = re.compile(r"^(builtin|preset)\.[A-Za-z0-9_.-]{1,80}$")
CHECKPOINT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,199}$")    # a file name ComfyUI lists; no paths
LISTS = ("aesthetic", "lighting", "detail", "palette")
TEXTS = ("medium", "default_setting", "default_clothing")
CAMERA = ("lens", "aperture", "composition", "pose")
BUILT_IN_ID = "builtin.cinematic_aristocratic_fantasy"
# A border (BORDERS_AND_TASKS_PLAN.md D-1, D-3): the model draws the frame; code letters the name.
LETTERINGS = ("roman", "oldbook", "blackletter", "script", "plain")
LETTERING_LABEL = {"roman": "Roman capitals", "oldbook": "Old book", "blackletter": "Blackletter",
                   "script": "Script", "plain": "Plain serif"}
BORDER_FIELDS = ("description", "name", "lettering")

# The brief's section 6 SDXL negative baseline. Z-Image Turbo and FLUX.2 Klein run at CFG 1, where a
# negative is never read, so their profiles carry none.
SDXL_NEGATIVE = (
    "anime, cartoon, illustration, digital painting, oil painting, CGI, 3D render, video game character, "
    "plastic skin, waxy skin, excessive skin smoothing, airbrushed face, doll-like features, exaggerated eyes, "
    "glowing eyes, excessive makeup, oversaturated colors, exaggerated fantasy armor, cosplay, artificial "
    "lighting, distorted anatomy, asymmetrical eyes, duplicate faces, extra people, blurry face, low "
    "resolution, text, watermark, signature, border")

# The three model profiles that ship (D-2): what is installed on this machine and tested by Iguana Studio.
PROFILES: dict[str, dict] = {
    "sdxl": {"family": "sdxl", "checkpoint": "juggernautXL_ragnarokBy.safetensors", "width": 896,
             "height": 1152, "steps": 30, "sampler": "dpmpp_2m", "scheduler": "karras", "cfg": 6.0,
             "negative": SDXL_NEGATIVE},
    "zimage": {"family": "zimage", "checkpoint": "z_image_turbo_bf16.safetensors", "width": 896,
               "height": 1152, "steps": 8, "sampler": "res_multistep", "scheduler": "simple", "cfg": 1.0,
               "negative": ""},
    "flux2": {"family": "flux2", "checkpoint": "flux-2-klein-4b.safetensors", "width": 896, "height": 1152,
              "steps": 4, "sampler": "euler", "scheduler": "simple", "cfg": 1.0, "negative": ""},
}

_BUILT_IN = {
    "schema": SCHEMA, "version": VERSION, "name": "Cinematic Aristocratic Fantasy",
    "style": {
        "medium": "Cinematic photorealistic photography",
        "aesthetic": ["historical fantasy", "dark academia", "aristocratic elegance", "restrained magical realism"],
        "lighting": ["warm directional natural light", "soft golden rim light", "realistic shadows"],
        "detail": ["authentic skin texture", "individual hair strands", "natural facial anatomy",
                   "subtle imperfections", "intricate fabric embroidery"],
        "palette": ["antique gold", "forest green", "deep navy", "black", "warm earthy tones"],
        "camera": {"lens": "85mm", "aperture": "f/2.0", "composition": "head-and-shoulders",
                   "pose": "three-quarter portrait"},
        "default_setting": "ancestral manor library, antique bookshelves, polished wood, leaded-glass windows",
        "default_clothing": "historical tailoring, embroidered velvet, linen and understated jewelry",
    },
    # FLUX.2 Klein: the user's pick from three samples of one NPC on this machine (N3 Q-1, S-8): the closest
    # to the description, and the fastest.
    "model": dict(PROFILES["flux2"]),
}


# The presets npc_maker ships (PRESETS_PLAN.md D-2), seeded once into the app-wide library: the same look on
# FLUX.2 Klein (the default, N3 Q-1) and on SDXL, for a machine with room only for an SDXL model (D-6).
SDXL_PRESET_ID = BUILT_IN_ID + "_sdxl"
MAX_PRESETS = 20
SDXL_TUNED = {"family": "sdxl", "checkpoint": "juggernautXL_ragnarokBy.safetensors", "width": 832,
              "height": 1216, "steps": 35, "sampler": "dpmpp_2m_sde", "scheduler": "karras", "cfg": 4.5,
              "negative": SDXL_NEGATIVE}


def presets() -> dict:
    """{id: document} of the shipped presets, in the order a project lists them."""
    flux = {**copy.deepcopy(_BUILT_IN), "fallback": SDXL_PRESET_ID}      # no room for FLUX.2: SDXL (D-4)
    sdxl = {**copy.deepcopy(_BUILT_IN), "name": "Cinematic Aristocratic Fantasy (SDXL)", "model": dict(SDXL_TUNED)}
    return {BUILT_IN_ID: flux, SDXL_PRESET_ID: sdxl}


class TemplateError(ValueError):
    """`field` is the part of the document that is wrong, as a dotted path."""

    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field


def built_in() -> dict:
    return copy.deepcopy(_BUILT_IN)


def _text(value: Any, field: str, limit: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise TemplateError(field, "text")
    value = " ".join(value.split())
    if required and not value:
        raise TemplateError(field, "needed")
    if len(value) > limit:
        raise TemplateError(field, f"at most {limit} characters")
    return value


def _list(value: Any, field: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise TemplateError(field, "a list of short phrases")
    if len(value) > LIST_MAX:
        raise TemplateError(field, f"at most {LIST_MAX} phrases")
    out = []
    for i, item in enumerate(value):
        item = _text(item, f"{field}[{i}]", ITEM_MAX)
        if item and item.lower() not in (o.lower() for o in out):
            out.append(item)
    return out


def _int(value: Any, field: str, low: int, high: int, step: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TemplateError(field, "a whole number")
    if not low <= value <= high or value % step:
        raise TemplateError(field, f"{low}–{high}" + (f", a multiple of {step}" if step > 1 else ""))
    return value


def _object(value: Any, field: str, allowed) -> dict:
    if not isinstance(value, dict):
        raise TemplateError(field, "an object")
    extra = sorted(set(value) - set(allowed))
    if extra:
        raise TemplateError(f"{field}.{extra[0]}" if field else extra[0], "not a field of a portrait template")
    return value


def check(doc: Any) -> dict:
    """The template as kept: checked and tidied. TemplateError names the field."""
    doc = _object(doc, "", ("schema", "version", "name", "style", "model", "fallback", "border"))
    if doc.get("schema") != SCHEMA:
        raise TemplateError("schema", f'must be "{SCHEMA}"')
    if doc.get("version") != VERSION:
        raise TemplateError("version", f"must be {VERSION}")
    style = _object(doc.get("style", {}), "style", (*TEXTS, *LISTS, "camera"))
    camera = _object(style.get("camera") or {}, "style.camera", CAMERA)
    model = _object(doc.get("model"), "model", tuple(PROFILES["sdxl"]))

    family = model.get("family")
    if family not in FAMILIES:
        raise TemplateError("model.family", "one of " + ", ".join(FAMILIES))
    checkpoint = model.get("checkpoint")
    if not isinstance(checkpoint, str) or not CHECKPOINT.match(checkpoint):
        raise TemplateError("model.checkpoint", "a model file name as ComfyUI lists it")
    if model.get("sampler") not in SAMPLERS:
        raise TemplateError("model.sampler", "one of " + ", ".join(SAMPLERS))
    if model.get("scheduler") not in SCHEDULERS:
        raise TemplateError("model.scheduler", "one of " + ", ".join(SCHEDULERS))
    cfg = model.get("cfg")
    if isinstance(cfg, bool) or not isinstance(cfg, (int, float)) or not 0 < cfg <= CFG_MAX:
        raise TemplateError("model.cfg", f"a number above 0, at most {CFG_MAX:g}")

    fallback = doc.get("fallback") or None
    if fallback is not None and (not isinstance(fallback, str) or not PRESET_ID.match(fallback)):
        raise TemplateError("fallback", "a preset's id, to draw with when this model isn't installed")
    border = _border(doc.get("border"))
    return {
        **({"fallback": fallback} if fallback else {}),
        **({"border": border} if border else {}),
        "schema": SCHEMA, "version": VERSION,
        "name": _text(doc.get("name"), "name", NAME_MAX, required=True),
        "style": {**{k: _text(style.get(k), f"style.{k}", TEXT_MAX) for k in TEXTS},
                  **{k: _list(style.get(k), f"style.{k}") for k in LISTS},
                  "camera": {k: _text(camera.get(k), f"style.camera.{k}", ITEM_MAX) for k in CAMERA}},
        "model": {"family": family, "checkpoint": checkpoint,
                  "width": _int(model.get("width"), "model.width", SIZE_MIN, SIZE_MAX, SIZE_STEP),
                  "height": _int(model.get("height"), "model.height", SIZE_MIN, SIZE_MAX, SIZE_STEP),
                  "steps": _int(model.get("steps"), "model.steps", 1, STEPS_MAX),
                  "sampler": model["sampler"], "scheduler": model["scheduler"], "cfg": float(cfg),
                  "negative": _text(model.get("negative"), "model.negative", NEGATIVE_MAX)},
    }


def _border(value: Any) -> Optional[dict]:
    """The checked border, or None for none (absent, or no description)."""
    if value is None:
        return None
    b = _object(value, "border", BORDER_FIELDS)
    description = _text(b.get("description"), "border.description", TEXT_MAX)
    name = b.get("name", False)
    if not isinstance(name, bool):
        raise TemplateError("border.name", "true or false")
    lettering = b.get("lettering") or LETTERINGS[0]
    if lettering not in LETTERINGS:
        raise TemplateError("border.lettering", "one of " + ", ".join(LETTERINGS))
    return {"description": description, "name": name, "lettering": lettering} if description else None


# --- style files: export and import --------------------------------------------------------------
# One style is its template document as it is (SCHEMA above); several go in a bundle. Import reads either.
BUNDLE_SCHEMA = "npc_maker.portrait_styles"
FILE_MAX = 1024 * 1024
FILE_STYLES_MAX = MAX_PER_PROJECT


def bundle(docs: list) -> dict:
    """Several styles as one file."""
    return {"schema": BUNDLE_SCHEMA, "version": VERSION, "styles": [check(d) for d in docs]}


def read_file(text: Any) -> list:
    """The styles in an exported file (one style, or a bundle), each checked. TemplateError names which
    style and field is wrong ("styles[2].model.cfg")."""
    import json
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    if not isinstance(text, str) or not text.strip():
        raise TemplateError("file", "an exported portrait style (.json)")
    if len(text.encode("utf-8")) > FILE_MAX:
        raise TemplateError("file", f"at most {FILE_MAX // 1024} KB")
    try:
        doc = json.loads(text)
    except ValueError:
        raise TemplateError("file", "not JSON: an exported portrait style is a .json file") from None
    if not isinstance(doc, dict):
        raise TemplateError("file", "an exported portrait style")
    if doc.get("schema") == SCHEMA:
        return [check(doc)]
    if doc.get("schema") != BUNDLE_SCHEMA:
        raise TemplateError("schema", f'not a portrait style file (expected "{SCHEMA}" or "{BUNDLE_SCHEMA}")')
    if doc.get("version") != VERSION:
        raise TemplateError("version", f"must be {VERSION}")
    styles = doc.get("styles")
    if not isinstance(styles, list) or not styles:
        raise TemplateError("styles", "a list of portrait styles")
    if len(styles) > FILE_STYLES_MAX:
        raise TemplateError("styles", f"at most {FILE_STYLES_MAX} in one file")
    out = []
    for i, s in enumerate(styles):
        try:
            out.append(check(s))
        except TemplateError as exc:
            raise TemplateError(f"styles[{i}].{exc.field}" if exc.field else f"styles[{i}]",
                                str(exc).split(": ", 1)[-1]) from None
    return out


def json_schema() -> dict:
    """The same rules as JSON Schema (committed as openapi/portrait_template.v1.schema.json)."""
    phrase = {"type": "string", "maxLength": ITEM_MAX}
    text = {"type": "string", "maxLength": TEXT_MAX}
    size = {"type": "integer", "minimum": SIZE_MIN, "maximum": SIZE_MAX, "multipleOf": SIZE_STEP}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:jotunheim:npc_maker:portrait_template:v1",
        "title": "npc_maker portrait template, version 1",
        "type": "object", "additionalProperties": False,
        "required": ["schema", "version", "name", "model"],
        "properties": {
            "schema": {"const": SCHEMA}, "version": {"const": VERSION},
            "name": {"type": "string", "minLength": 1, "maxLength": NAME_MAX},
            "fallback": {"type": "string", "pattern": PRESET_ID.pattern,
                         "description": "A preset to draw with when this template's model files aren't installed "
                                        "in ComfyUI (one step, never a chain)"},
            "border": {"type": "object", "additionalProperties": False,
                       "description": "A frame the image model draws around the portrait; with name, the "
                                      "character's name lettered on a plate at its foot. No description: none",
                       "properties": {"description": text, "name": {"type": "boolean"},
                                      "lettering": {"enum": list(LETTERINGS)}}},
            "style": {"type": "object", "additionalProperties": False, "properties": {
                **{k: text for k in TEXTS},
                **{k: {"type": "array", "maxItems": LIST_MAX, "items": phrase} for k in LISTS},
                "camera": {"type": "object", "additionalProperties": False,
                           "properties": {k: phrase for k in CAMERA}}}},
            "model": {"type": "object", "additionalProperties": False,
                      "required": ["family", "checkpoint", "width", "height", "steps", "sampler", "scheduler", "cfg"],
                      "properties": {
                          "family": {"enum": list(FAMILIES)},
                          "checkpoint": {"type": "string", "pattern": CHECKPOINT.pattern},
                          "width": size, "height": size,
                          "steps": {"type": "integer", "minimum": 1, "maximum": STEPS_MAX},
                          "sampler": {"enum": list(SAMPLERS)}, "scheduler": {"enum": list(SCHEDULERS)},
                          "cfg": {"type": "number", "exclusiveMinimum": 0, "maximum": CFG_MAX},
                          "negative": {"type": "string", "maxLength": NEGATIVE_MAX}}},
        },
    }


if __name__ == "__main__":
    import json
    import sys
    json.dump(json_schema(), sys.stdout, indent=2)
    sys.stdout.write("\n")
