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


def system_instruction(s: Settings) -> str:
    return SYSTEM.format(lang=LANG_NAMES.get(s.language, s.language), name=s.comedian_name or "the comedian")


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


def image_prompt(s: Settings, scene: str, n_refs: int) -> str:
    who = s.comedian_name or "the comedian"
    looks = f" ({s.comedian_notes.strip()})" if s.comedian_notes.strip() else ""
    ref = (f"The attached {n_refs} photo(s) show {who}{looks}. Keep this person's face and likeness recognisable "
           f"and consistent, as the main character. " if n_refs else f"Main character: {who}{looks}. ")
    return (f"{ref}Draw this scene: {scene}\n"
            f"Style: {style_text(s)}. Wide {s.aspect_ratio} composition for a stage screen, "
            f"main character large and clearly visible. Absolutely no text, letters or captions in the image.")


def openai_prompt(s: Settings, scene: str, age: int, n_refs: int) -> str:
    """gpt-image: style first and repeated, explicit age change. With a reference photo the model tends to copy
    the photo (adult face, photo-realism), so it is told to redraw the person, not to paste the photo."""
    who = s.comedian_name or "the comedian"
    looks = f" ({s.comedian_notes.strip()})" if s.comedian_notes.strip() else ""
    style = style_text(s)
    a = age_text(age)
    if n_refs:
        person = (f"The attached photo(s) are ONLY a face reference for the main character, {who}{looks}. "
                  f"Do not copy the photo: redraw this person completely in the art style, keeping the face "
                  f"recognisable (face shape, eyes, nose, eyebrows, hairline). ")
    else:
        person = f"Main character: {who}{looks}. "
    if a:
        young = ("round chubby cheeks, big eyes, small nose, smooth skin, no stubble, child-sized head and body"
                 if age <= 12 else "youthful smooth face, no stubble, slimmer teenage face and body"
                 if age <= 19 else "")
        person += (f"IMPORTANT — AGE: in this scene the main character is {a}, NOT the adult from the photo. "
                   f"De-age the character: draw how this person looked at {age}" + (f" ({young})" if young else "") +
                   f", keeping only family resemblance (eyes, eyebrows, nose shape, hair). Age-appropriate clothes. ")
    return (f"Art style: {style}. Not a photograph, not photorealistic.\n"
            f"{person}\n"
            f"Scene: {scene}\n"
            f"Wide 16:9 composition for a stage screen, main character large and clearly visible. "
            f"No text, letters or captions. Remember the style: {style}.")


def ref_prompt(s: Settings, scene: str, n_refs: int) -> str:
    """For models that take reference photos by index (FLUX.2 on Cloudflare)."""
    who = s.comedian_name or "the comedian"
    looks = f" ({s.comedian_notes.strip()})" if s.comedian_notes.strip() else ""
    if n_refs:
        idx = ", ".join(f"image {i}" for i in range(n_refs))
        ref = (f"The person in {idx} is {who}{looks}. Use that person's face as the main character, "
               f"recognisable, drawn in the style below. ")
    else:
        ref = f"Main character: {who}{looks}. "
    return (f"{ref}Scene: {scene} Style: {style_text(s)}. Wide cinematic composition, "
            f"main character large and clearly visible, no text or letters.")


def short_prompt(s: Settings, scene: str) -> str:
    """SDXL-class models read only ~77 CLIP tokens: scene first, then a short style."""
    looks = f", {s.comedian_notes.strip()}" if s.comedian_notes.strip() else ""
    style = style_text(s).split(",")[:3]
    return f"{scene}{looks}. {', '.join(x.strip() for x in style)}"
