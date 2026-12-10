"""Prompts: live scene extraction (system instruction) and image generation."""
from __future__ import annotations

from .config import Settings

LANG_NAMES = {"hy": "Armenian (incl. street slang, Russian/English loanwords)", "ru": "Russian", "en": "English"}

STYLES = {
    "comic": "bold humorous comic-book illustration, thick ink outlines, flat vivid colors, halftone shading, "
             "expressive exaggerated faces, single panel, no text, no speech bubbles",
    "caricature": "funny caricature drawing, big head small body, exaggerated facial features, "
                  "clean watercolor and ink, warm colors, white-ish background, no text",
    "cartoon": "modern 3D cartoon animation still, soft lighting, playful, expressive, cinematic, no text",
    "sketch": "loose pencil and marker sketch, storyboard style, quick energetic lines, a few color accents, no text",
}

SYSTEM = """You are the silent visual director of a live stand-up comedy show.
You hear the comedian's microphone in real time. The comedian mostly speaks {lang}.
The comedian is {name}.

Your only job: when the comedian is telling a story and describes a concrete, funny, visual moment
(a situation, a place, an action, a character, an absurd image), call the function `show_flashback`
with a short English description of that scene, so an illustrator can draw it on the big screen.

Rules:
- The comedian ({name}) is ALWAYS the main character of the scene, unless the story is clearly about
  someone else — then the comedian is still visible in the scene (watching, reacting).
- `scene`: one vivid English sentence, 15-35 words: who, doing what, where, the funny detail, emotion.
  Translate slang by meaning, not word by word. Keep it visual — no abstract ideas, no quotes.
- `age`: how old the comedian is IN THIS SCENE, from the story ("in 10th grade" -> 16, "in kindergarten" -> 5,
  "in the army" -> 19, "at university" -> 19, "when I was a kid" -> 8, "my wedding" -> 27). Keep the age of the
  story going until the comedian moves to another time. 0 if it is the present or not said.
- `caption`: 2-5 words, a punchy title in the comedian's language (optional).
- Do NOT call the function for: crowd work, greetings, filler, jokes without a visual image,
  laughter, applause, music, noise, or the same scene that you already sent.
- Prefer the moment of the punchline image. At most one call every few seconds.
- Never speak, never answer, never comment. If you must respond, respond with silence ("").
"""


def ref_name(s: Settings, file: str) -> str:
    """Who is on a reference photo; "" = the comedian."""
    n = s.ref_names.get(file, "").strip()
    return "" if n.lower() == (s.comedian_name or "").strip().lower() else n


def cast(s: Settings, files: list[str]) -> list[str]:
    """Other characters that have photos (besides the comedian), in upload order, no duplicates."""
    out: list[str] = []
    for f in files:
        n = ref_name(s, f)
        if n and n.lower() not in (x.lower() for x in out):
            out.append(n)
    return out


def cast_rules(names: list[str]) -> str:
    if not names:
        return ""
    return (f"\nOther recurring characters of the comedian's stories (we have their photos): {', '.join(names)}.\n"
            f"When the story is about one of them (in any language or form: e.g. \"mayrik\", \"мама\", \"my mom\" "
            f"for Mom), write that EXACT name, spelled as above, in the scene so the illustrator draws the right "
            f"face. Do not invent these names for other people.\n")


def system_instruction(s: Settings, cast_names: list[str] | None = None) -> str:
    return (SYSTEM.format(lang=LANG_NAMES.get(s.language, s.language), name=s.comedian_name or "the comedian")
            + cast_rules(cast_names or []))


def roster(s: Settings, refs: list[tuple[str, str]]) -> str:
    """'Photo 1: the comedian Arman. Photo 2: Mom.' for models that take several photos in order."""
    who = s.comedian_name or "the comedian"
    return " ".join(f"Photo {i + 1}: {n or who + ' (main character)'}." for i, (_, n) in enumerate(refs))


def age_text(age: int) -> str:
    if age <= 0:
        return ""
    if age <= 3:
        kind = "toddler"
    elif age <= 12:
        kind = "child"
    elif age <= 19:
        kind = "teenager"
    elif age <= 29:
        kind = "young adult"
    else:
        kind = "adult"
    return f"a {age}-year-old {kind}"


def with_age(scene: str, age: int) -> str:
    """Put the comedian's age in the scene first, so even 77-token CLIP prompts see it."""
    a = age_text(age)
    if not a:
        return scene
    return (f"The comedian as {a} (a younger version of the same person: same face features, "
            f"age-appropriate face, body and clothes). {scene}")


def style_text(s: Settings) -> str:
    if s.style == "custom" and s.custom_style.strip():
        return s.custom_style.strip()
    return STYLES.get(s.style, STYLES["comic"])


def image_prompt(s: Settings, scene: str, refs: list[tuple[str, str]]) -> str:
    who = s.comedian_name or "the comedian"
    looks = f" ({s.comedian_notes.strip()})" if s.comedian_notes.strip() else ""
    others = any(n for _, n in refs)
    ref = ((f"Attached photos — {roster(s, refs)} {who}{looks} is the main character. Keep every pictured "
            f"person's face recognisable and do not merge them. " if others else
            f"The attached {len(refs)} photo(s) show {who}{looks}. Keep this person's face and likeness recognisable "
            f"and consistent, as the main character. ") if refs else f"Main character: {who}{looks}. ")
    return (f"{ref}Draw this scene: {scene}\n"
            f"Style: {style_text(s)}. Wide {s.aspect_ratio} composition for a stage screen, "
            f"main character large and clearly visible. Absolutely no text, letters or captions in the image.")


def openai_prompt(s: Settings, scene: str, age: int, refs: list[tuple[str, str]]) -> str:
    """gpt-image: style first and repeated, explicit age change. With a reference photo the model tends to copy
    the photo (adult face, photo-realism), so it is told to redraw the person, not to paste the photo."""
    who = s.comedian_name or "the comedian"
    looks = f" ({s.comedian_notes.strip()})" if s.comedian_notes.strip() else ""
    style = style_text(s)
    a = age_text(age)
    if any(n for _, n in refs):
        person = (f"The attached photos are ONLY face references — {roster(s, refs)} The main character is "
                  f"{who}{looks}. Do not copy the photos: redraw every pictured person completely in the art style, "
                  f"each face recognisable (face shape, eyes, nose, eyebrows, hairline), never merge two people. ")
    elif refs:
        person = (f"The attached photo(s) are ONLY a face reference for the main character, {who}{looks}. "
                  f"Do not copy the photo: redraw this person completely in the art style, keeping the face "
                  f"recognisable (face shape, eyes, nose, eyebrows, hairline). ")
    else:
        person = f"Main character: {who}{looks}. "
    if a:
        young = ("round chubby cheeks, big eyes, small nose, smooth skin, no stubble, child-sized head and body"
                 if age <= 12 else "youthful smooth face, no stubble, slimmer teenage face and body"
                 if age <= 19 else "")
        person += (f"IMPORTANT — AGE: in this scene the main character ({who}) is {a}, NOT the adult from the photo. "
                   f"De-age the character: draw how this person looked at {age}" + (f" ({young})" if young else "") +
                   f", keeping only family resemblance (eyes, eyebrows, nose shape, hair). Age-appropriate clothes. "
                   f"Other people look as they did at that time. ")
    return (f"Art style: {style}. Not a photograph, not photorealistic.\n"
            f"{person}\n"
            f"Scene: {scene}\n"
            f"Wide 16:9 composition for a stage screen, main character large and clearly visible. "
            f"No text, letters or captions. Remember the style: {style}.")


def ref_prompt(s: Settings, scene: str, refs: list[tuple[str, str]]) -> str:
    """For models that take reference photos by index (FLUX.2 on Cloudflare)."""
    who = s.comedian_name or "the comedian"
    looks = f" ({s.comedian_notes.strip()})" if s.comedian_notes.strip() else ""
    if refs:
        people: dict[str, list[str]] = {}
        for i, (_, n) in enumerate(refs):
            people.setdefault(n, []).append(f"image {i}")
        parts = [f"The person in {', '.join(idx)} is " + (f"{who}{looks}, the main character" if not n else n)
                 for n, idx in people.items()]
        ref = ". ".join(parts) + ". Keep their faces recognisable, drawn in the style below. "
    else:
        ref = f"Main character: {who}{looks}. "
    return (f"{ref}Scene: {scene} Style: {style_text(s)}. Wide cinematic composition, "
            f"main character large and clearly visible, no text or letters.")


def short_prompt(s: Settings, scene: str) -> str:
    """SDXL-class models read only ~77 CLIP tokens: scene first, then a short style."""
    looks = f", {s.comedian_notes.strip()}" if s.comedian_notes.strip() else ""
    style = style_text(s).split(",")[:3]
    return f"{scene}{looks}. {', '.join(x.strip() for x in style)}"
