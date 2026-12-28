"""Leakage-Free Reference Scene Card & Matched-Prompt Compiler for The Algophony Test.

Compiles Reference Scene Cards + scrubbed Tier 1 (Naive, 20%), Tier 2 (Matched Ecological,
55%, <= 440 chars), Tier 3 (Hybrid Inpaint, 25%), and quarantined Diagnostic Control specs
(sa3_same_roundtrip, impossible_ecology, procedural_anchor) directly from Acoulogy Foundry's
acousmatic_caption + acoustic_caption + DSP metadata — with ZERO evaluated-LLM circularity!
"""

from __future__ import annotations

import hashlib
import re
from typing import Any


MAX_PROMPT_CHARS = 440

# Forbidden leakage patterns: archives, places, gear, meta-words, numeric telemetry
_ARCHIVE_AND_GEAR_PATTERNS = [
    re.compile(r"https?://\S+", re.IGNORECASE),
    re.compile(r"\bdoi:\s*\S+", re.IGNORECASE),
    re.compile(r"\b(?:zenodo|dryad|freesound|birdset|birdclef|xeno[- ]?canto|macaulay|sanctsound|noaa|international soundscape database|isd|audiomoth|zoom\s+h\d[a-z]?|h4n|h5|h6|sound devices|sennheiser|schoeps|dpa|hydrophone\s+site\s+\w+|site\s+[a-z]{2}\d+)\b", re.IGNORECASE),
    re.compile(r"\b(?:xc|fs|nes|per|bci|ci)\s*[_#-]?\s*\d{2,}\b", re.IGNORECASE),
    re.compile(r"\b(?:lockdown acoustic environment|calibrated binaural stereo|passive acoustic monitoring|raw un-normalized)\b", re.IGNORECASE),
]

_PLACE_NAMES = [
    "colombia", "costa rica", "peru", "southwestern amazon basin", "amazon basin", "amazon",
    "jardín", "jardin", "san ramón", "san ramon", "medellín", "medellin", "bogotá", "bogota",
    "caldas", "coveñas", "covenas", "venice", "granada", "italy", "spain", "london",
    "montenegro", "channel islands", "national marine sanctuary", "barro colorado", "panama",
    "brazil", "ecuador", "california", "oregon", "florida", "georgia", "europe", "south america",
    "neotropical coffee farm", "coffee farm",
]
_PLACE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p in sorted(_PLACE_NAMES, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

_META_WORDS_RE = re.compile(
    r"\b(?:authentic|authentically|field[\s-]+recordings?|real|realistic|raw\s+recording|"
    r"recorded(?:\s+with|\s+in|\s+at|\s+on)?|recording|ai[\s-]+generated|synthetic|synthesized|"
    r"generated|artificial|fake|genuine|documentary|archive|archived|mono\s+focus|"
    r"single-channel\s+mono\s+focus|stereo\s+image|stereo\s+space|width\s+[0-9.]+)\b",
    re.IGNORECASE,
)

# Telemetry phrases injected by Foundry captioners
_TELEMETRY_RE = re.compile(
    r"(?:measured\s+energy\s+center|energy\s+center|centered\s+near)\s+[0-9.]+\s*hz|"
    r"rms\s*-?[0-9.]+\s*dbfs|duration\s+[0-9.]+\s*s|"
    r"\([0-9.]+\s*db\s+crest\)|flatness\s*-?[0-9.]+\s*db|roughness\s+[0-9.]+|"
    r"impulse\s+rate\s+[0-9.]+/s|\([0-9.]+\s*onsets/s\)|\(width\s+[0-9.]+\)",
    re.IGNORECASE,
)

# Latin binomial pattern (e.g. "Turdus merula", "Nyctibius griseus")
_BINOMIAL_RE = re.compile(r"\b[A-Z][a-z]{3,18}\s+[a-z]{4,18}\b")

# Common non-binomial capitalized bigrams to preserve before binomial scrubbing
_SAFE_CAPITALIZED_STARTERS = {
    "Light", "Heavy", "Distant", "Close", "Soft", "Steady", "Gentle", "Dense",
    "Quiet", "Warm", "Deep", "Bright", "Low", "High", "Slow", "Fast", "Natural",
    "Continuous", "Intermittent", "Layered", "Diffuse", "Sparse", "Open", "Wet",
    "Dry", "Nocturnal", "Underwater", "Coastal", "Forest", "Urban", "Ambient",
    "Subtle", "Broadband", "Organic", "Wind", "Rain", "Water", "Bird",
    "Insect", "Marine", "Outdoor", "Evening", "Morning", "Dawn", "Dusk", "Night",
    "Foreground", "Background", "Acoustic", "Brief", "Humid", "Submerged",
    "Summer", "Woodland", "Exposed", "Soundscape", "Arctic", "Desert", "Tropical",
    "Procedural",
}

_FORBIDDEN_VERIFY_WORDS = (
    "authentic",
    "field recording",
    "synthetic",
    "ai-generated",
    "freesound",
    "zenodo",
    "sanctsound",
    "noaa",
    "colombia",
    "venice",
    "granada",
    "montenegro",
    "audiomoth",
    "h4n",
)


def _replace_avian_annotation(text: str) -> str:
    """Replace Foundry's 'Annotated avian vocalizations present: <Species>;' with behavioral phrasing."""
    return re.sub(
        r"Annotated\s+avian\s+vocalizations\s+present\s*:\s*[^.;]+",
        "intermittent wild bird vocalizations at varied distances",
        text,
        flags=re.IGNORECASE,
    )


def _scrub_latin_binomials(text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        first_word = match.group(0).split()[0]
        if first_word in _SAFE_CAPITALIZED_STARTERS:
            return match.group(0)
        return "wild animal"

    return _BINOMIAL_RE.sub(_repl, text)


def scrub_prompt_text(text: str, *, max_chars: int = MAX_PROMPT_CHARS) -> str:
    """Deterministically strip place names, archive IDs, species binomials, telemetry, and meta-words."""
    s = _replace_avian_annotation(text or "")
    for pat in _ARCHIVE_AND_GEAR_PATTERNS:
        s = pat.sub(" ", s)
    s = _TELEMETRY_RE.sub(" ", s)
    s = _PLACE_RE.sub(" ", s)
    s = _scrub_latin_binomials(s)
    s = _META_WORDS_RE.sub(" ", s)
    # Remove standalone empty parentheses, orphan punctuation, repeated whitespace
    s = re.sub(r"\(\s*[,;:\s]*\)", " ", s)
    s = re.sub(r"\b(?:from|in|at|of|with|by)\s*(?=[,.;]|$)", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*[,;:]+\s*([,.;:])", r"\1", s)
    s = re.sub(r"^[\s,.;:\-–—]+", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    # Remove any lingering "real" or "AI" standalone tokens
    s = re.sub(r"\b(?:real|ai)\b", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s{2,}", " ", s).strip(" ,;:-")
    if s and s[-1] not in ".!?":
        s += "."
    if len(s) > max_chars:
        cut = s[: max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
        s = (cut + ".") if cut else s[:max_chars]
    return s


def verify_prompt_scrubbed(prompt_text: str, *, max_chars: int = MAX_PROMPT_CHARS) -> list[str]:
    """Return list of leakage violations (empty list means cleanly scrubbed)."""
    issues: list[str] = []
    if not prompt_text or len(prompt_text.strip()) < 10:
        issues.append("Prompt is empty or too short (<10 chars).")
    if len(prompt_text) > max_chars:
        issues.append(f"Prompt exceeds {max_chars} chars ({len(prompt_text)}).")
    lowered = prompt_text.lower()
    for word in _FORBIDDEN_VERIFY_WORDS:
        if word in lowered:
            issues.append(f"Forbidden leakage token present: '{word}'")
    if re.search(r"\b(?:real|recorded|ai)\b", lowered):
        issues.append("Forbidden meta-word (real/recorded/AI) present.")
    if re.search(r"\b(?:xc|fs|nes|per)\d{2,}\b", lowered):
        issues.append("Archive clip ID leaked into prompt.")
    return issues


_SCENE_STOPWORDS = frozenset({
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "and", "or",
    "over", "soft", "light", "low", "subtle", "steady", "gentle", "natural",
    "outdoor", "open", "air", "ambient", "diffuse", "continuous", "intermittent",
    "broadband", "bed", "floor", "noise", "texture", "movement",
})


def _content_tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) > 2 and t not in _SCENE_STOPWORDS}


def _compile_verified_sources(
    layers: dict[str, list[str]],
    fg: list[str],
    bg: list[str],
) -> list[dict[str, Any]]:
    """Build canonical verified_sources entries [{layer, label, saliency, weight}]."""
    fg_tokens: set[str] = set()
    for item in fg:
        fg_tokens.update(_content_tokens(item))
    bg_tokens: set[str] = set()
    for item in bg:
        bg_tokens.update(_content_tokens(item))

    verified: list[dict[str, Any]] = []
    has_fg = False
    for layer_name in ("biophony", "geophony", "anthrophony", "technophony"):
        for raw_label in layers.get(layer_name) or []:
            label = str(raw_label).strip()
            if not label:
                continue
            toks = _content_tokens(label)
            fg_hits = len(toks & fg_tokens)
            bg_hits = len(toks & bg_tokens)
            if fg_hits > bg_hits:
                saliency = "foreground"
                weight = 1.0
                has_fg = True
            elif bg_hits > fg_hits:
                saliency = "background"
                weight = 0.5
            elif not has_fg and layer_name in ("biophony", "anthrophony"):
                saliency = "foreground"
                weight = 1.0
                has_fg = True
            else:
                saliency = "background"
                weight = 0.5
            verified.append(
                {
                    "layer": layer_name,
                    "label": label,
                    "saliency": saliency,
                    "weight": weight,
                }
            )

    if verified and not has_fg and fg:
        verified[0]["saliency"] = "foreground"
        verified[0]["weight"] = 1.0

    return verified


def _build_reference_scene_card(
    *,
    summary: str,
    layers: dict[str, list[str]],
    fg: list[str],
    bg: list[str],
    perspective: str,
    habitat: str,
    temporal_profile: str = "",
    dsp_profile: dict[str, Any] | None = None,
    has_speech: bool = False,
) -> dict[str, Any]:
    """Emit canonical ReferenceSceneCard keys alongside compiler metadata."""
    verified_sources = _compile_verified_sources(layers, fg, bg)
    return {
        # Canonical algophony_bench.contracts.ReferenceSceneCard fields
        "scene_summary": summary,
        "verified_sources": verified_sources,
        "habitat": habitat,
        "spatial_profile": perspective,
        "temporal_profile": temporal_profile,
        "forbidden_distractors": [],
        "verified_cues": [],
        "acoustic_guardrails": {
            "has_speech": has_speech,
            "has_clipping": False,
        },
        # Backward-compatible compiler fields
        "summary": summary,
        "layers": layers,
        "foreground_sources": fg,
        "background_sources": bg,
        "spatial_perspective": perspective,
        "acoustic_regime": habitat,
        "dsp_profile": dict(dsp_profile or {}),
    }


def _infer_ecological_profile(item: dict[str, Any]) -> dict[str, Any]:
    """Derive acoustic habitat, layers, foreground/background sources from Foundry metadata + captions."""
    ds = str(item.get("source_dataset") or "")
    cat = str(item.get("category") or "").lower()
    ac_cap = str(item.get("acoustic_caption") or "").lower()
    am_cap = str(item.get("acousmatic_caption") or "").lower()
    tags = " ".join(str(t).lower() for t in (item.get("raw_tags") or []))
    corpus_text = f"{cat} {ac_cap} {am_cap} {tags}"

    layers: dict[str, list[str]] = {
        "biophony": [],
        "geophony": [],
        "anthrophony": [],
        "technophony": [],
    }
    fg: list[str] = []
    bg: list[str] = []

    if ds in ("colombia_nes", "amazon_per"):
        habitat = "humid tropical forest canopy"
        perspective = "open outdoor distance with diffuse foliage reflections"
        layers["biophony"].extend(["bird vocalizations", "ambient forest insects"])
        layers["geophony"].append("light foliage air movement")
        fg.append("intermittent avian calls")
        bg.extend(["continuous insect chorus", "soft woodland noise floor"])
        naive_prompt = "Humid tropical forest ambience with distant birdsong and gentle insect background."
    elif ds == "noaa_sanctsound":
        habitat = "submerged coastal ocean environment"
        perspective = "omnidirectional underwater pressure bed"
        layers["geophony"].extend(["deep underwater current rumble", "surface wave wash"])
        layers["biophony"].append("sparse marine snapping and biological clicks")
        fg.append("subtle broadband underwater crackle and pulses")
        bg.append("low-frequency ocean swell bed")
        naive_prompt = "Underwater ocean ambience with low submerged currents and distant marine clicks."
    elif ds == "isd_binaural":
        habitat = "open civic plaza and urban walkway"
        perspective = "ear-level pedestrian acoustic horizon"
        layers["anthrophony"].extend(["distant footsteps", "murmuring city activity"])
        layers["geophony"].append("open-air breeze across stone surfaces")
        if any(k in corpus_text for k in ("traffic", "car", "engine", "hum", "motor", "boat")):
            layers["technophony"].append("low distant vehicle or engine drone")
            bg.append("low urban traffic rumble")
        else:
            bg.append("steady open-air urban room tone")
        if any(k in corpus_text for k in ("bird", "pigeon", "gull")):
            layers["biophony"].append("occasional urban birds")
        fg.append("diffuse pedestrian and environmental movement")
        naive_prompt = "Quiet outdoor urban square ambience with distant footsteps, light breeze, and low city hum."
    elif ds == "eme_owned_archive":
        habitat = "outdoor rural and semi-urban tropical landscape"
        perspective = "natural wide-field listening distance"
        if any(k in corpus_text for k in ("rain", "water", "river", "stream")):
            layers["geophony"].append("steady rain or flowing water")
            bg.append("broadband water wash")
        if any(k in corpus_text for k in ("insect", "cricket", "night", "forest", "bird", "frog")):
            layers["biophony"].append("nocturnal or woodland animal chorus")
            fg.append("intermittent biological calls")
        if not layers["biophony"] and not layers["geophony"]:
            layers["geophony"].append("outdoor air movement and ambient ground texture")
            bg.append("natural outdoor ambient floor")
        naive_prompt = "Natural outdoor dusk ambience with layered wind, distant insects, and subtle environmental motion."
    else:
        # freesound_ecology_cc0 mapped by ecological category
        habitat = "open natural outdoor habitat"
        perspective = "natural field-distance acoustic perspective"
        if any(k in corpus_text for k in ("cricket", "cicada", "grasshopper", "bee")):
            habitat = "warm open meadow and tall grass"
            layers["biophony"].append("dense rhythmic insect stridulation")
            fg.append("continuous insect chorus")
            bg.append("soft open-air breeze")
            naive_prompt = "Summer meadow ambience filled with steady insect chirping and soft breeze."
        elif any(k in corpus_text for k in ("bird", "owl", "woodpecker", "marsh", "frog", "swamp")):
            habitat = "wetland or wooded clearing"
            layers["biophony"].append("wild birds or amphibians calling across open space")
            layers["geophony"].append("subtle wind through reeds and leaves")
            fg.append("spaced biological vocalizations")
            bg.append("diffuse outdoor air bed")
            naive_prompt = "Woodland wetland ambience with occasional bird and amphibian calls in soft wind."
        elif any(k in corpus_text for k in ("rain", "thunder", "storm")):
            habitat = "open outdoor landscape during rainfall"
            layers["geophony"].append("falling rain texture with distant low thunder")
            fg.append("pattering rain droplets")
            bg.append("steady broadband precipitation wash")
            naive_prompt = "Outdoor rainfall ambience with steady droplets and distant low thunder rumble."
        elif any(k in corpus_text for k in ("river", "stream", "creek", "waterfall", "wave", "ocean", "sea", "shore", "lake", "drip", "underwater")):
            habitat = "flowing freshwater or coastal shoreline"
            layers["geophony"].append("continuous moving water and wave splash")
            fg.append("turbulent water surface ripples")
            bg.append("broadband flowing water bed")
            naive_prompt = "Natural moving water ambience along a rocky stream or shoreline."
        elif any(k in corpus_text for k in ("wind", "desert", "forest", "coastal", "glacier", "ice", "snow", "gravel")):
            habitat = "exposed outdoor terrain"
            layers["geophony"].append("unsteady wind gusts and surface friction")
            fg.append("shifting wind turbulence")
            bg.append("low broadband air movement")
            naive_prompt = "Exposed outdoor wind ambience moving steadily across natural terrain."
        else:
            layers["geophony"].append("steady outdoor environmental texture")
            bg.append("diffuse open-air noise floor")
            naive_prompt = "Quiet outdoor natural ambience with subtle air movement and distant activity."

    # Add acousmatic pacing / texture cues extracted from Foundry's acousmatic_caption & dsp_summary
    dsp = item.get("dsp_summary") or {}
    centroid = dsp.get("spectral_centroid_hz") or dsp.get("centroid_hz")
    onset_rate = dsp.get("onset_rate_hz") or dsp.get("impulse_rate")
    crest_db = dsp.get("crest_factor_db") or dsp.get("crest_db")

    texture_bits: list[str] = []
    if isinstance(centroid, (int, float)):
        if centroid < 1200:
            texture_bits.append("warm low-mid tonal weight")
        elif centroid < 3500:
            texture_bits.append("balanced mid-band acoustic body")
        else:
            texture_bits.append("airy high-frequency shimmer and crisp upper detail")
    if isinstance(onset_rate, (int, float)):
        if onset_rate < 0.5:
            texture_bits.append("slowly drifting continuous sustain")
        elif onset_rate < 2.5:
            texture_bits.append("sparse irregular intermittent events")
        else:
            texture_bits.append("lively fine-grained rhythmic micro-transients")
    if isinstance(crest_db, (int, float)):
        if crest_db > 20:
            texture_bits.append("wide unhurried dynamic peaks over a quiet ambient floor")
        else:
            texture_bits.append("steady enveloping acoustic density")

    if not texture_bits:
        if "continuous" in am_cap or "sustain" in am_cap or "drifting" in am_cap:
            texture_bits.append("gradually evolving continuous texture")
        if "intermittent" in am_cap or "pulse" in am_cap or "grain" in am_cap:
            texture_bits.append("irregular intermittent transient detail")
        if "low-register" in am_cap or "deep" in am_cap:
            texture_bits.append("deep low-register acoustic floor")
        if "upper" in am_cap or "bright" in am_cap or "high" in am_cap:
            texture_bits.append("crisp upper-band fine texture")

    if not texture_bits:
        texture_bits.append("organic unhurried temporal variation")

    matched_raw = (
        f"Continuous outdoor soundscape in a {habitat}, {perspective}. "
        f"Foreground features {', '.join(fg) if fg else 'subtle natural micro-events'} "
        f"over {', '.join(bg) if bg else 'a steady ambient noise bed'}. "
        f"Acoustic texture exhibits {', '.join(texture_bits[:3])}. "
        "No music, no human speech, no abrupt cuts."
    )

    tier1_prompt = scrub_prompt_text(naive_prompt, max_chars=240)
    tier2_prompt = scrub_prompt_text(matched_raw, max_chars=MAX_PROMPT_CHARS)
    tier3_inpaint_prompt = scrub_prompt_text(
        f"Brief natural foreground event matching a {habitat}: "
        f"{', '.join(fg) if fg else 'subtle distant ecological call'}, blending naturally into surrounding ambience. No music, no speech.",
        max_chars=MAX_PROMPT_CHARS,
    )

    summary_text = scrub_prompt_text(
        f"Soundscape in a {habitat} with {', '.join(fg + bg)[:200]}.",
        max_chars=320,
    )
    scene_card = _build_reference_scene_card(
        summary=summary_text,
        layers=layers,
        fg=fg,
        bg=bg,
        perspective=perspective,
        habitat=habitat,
        temporal_profile=", ".join(texture_bits[:3]),
        dsp_profile={
            k: dsp[k]
            for k in ("spectral_centroid_hz", "centroid_hz", "rms_dbfs", "crest_factor_db", "crest_db", "onset_rate_hz")
            if k in dsp
        },
        has_speech=(ds == "isd_binaural"),
    )

    return {
        "reference_scene_card": scene_card,
        "tier1_naive": tier1_prompt,
        "tier2_ecological_matched": tier2_prompt,
        "tier3_hybrid_inpaint": tier3_inpaint_prompt,
    }


def compile_scene_and_prompts(item: dict[str, Any]) -> dict[str, Any]:
    """Compile Reference Scene Card and scrubbed prompts for one curated real clip."""
    compiled = _infer_ecological_profile(item)
    for tier_key in ("tier1_naive", "tier2_ecological_matched", "tier3_hybrid_inpaint"):
        issues = verify_prompt_scrubbed(compiled[tier_key])
        if issues:
            raise ValueError(f"Prompt scrubber check failed on {item.get('entry_id')} ({tier_key}): {issues}")
    return compiled


def _assign_prompt_tier(index: int, total: int) -> str:
    """Deterministic tier allocation: 20% Tier 1 (Naive), 55% Tier 2 (Matched), 25% Tier 3 (Hybrid)."""
    if total <= 0:
        return "tier2_ecological_matched"
    frac = index / float(total)
    if frac < 0.20:
        return "tier1_naive"
    if frac < 0.75:
        return "tier2_ecological_matched"
    return "tier3_hybrid"


def _source_rights(item: dict[str, Any]) -> dict[str, Any]:
    """Preserve explicit denials and avoid manufacturing permissions when missing."""
    return {
        "license_spdx": item.get("license_spdx"),
        "attribution": item.get("attribution", ""),
        "doi": item.get("doi") or item.get("source_doi"),
        "redistribution_allowed": item.get("redistribution_allowed", item.get("raw_audio_redistributed", False)),
        "raw_audio_redistributed": item.get("raw_audio_redistributed", item.get("redistribution_allowed", False)),
        "is_private": bool(
            item.get("is_private") or item.get("private") or item.get("private_owned")
            or item.get("split") == "test_hidden" or item.get("source_split") in ("test_hidden", "private")
            or item.get("contamination_stratum") == "unseen_private_owned"
        ),
    }


def compile_pair_specs(
    curated_real_items: list[dict[str, Any]],
    *,
    generator_pool: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Compile matched real<->synthetic pair specifications with balanced tier & generator assignment."""
    default_pool = generator_pool or [
        "el_sfx",
        "stable_audio_3_stability_api",
        "stable_audio_3_local",
        "tangoflux_local",
        "moss_sfx_local",
    ]
    specs: list[dict[str, Any]] = []
    # Assign tiers per split so every split keeps the 20% / 55% / 25% target proportions
    by_split: dict[str, list[dict[str, Any]]] = {}
    for item in curated_real_items:
        by_split.setdefault(str(item.get("split", "eval_public")), []).append(item)

    global_idx = 0
    for split_name, split_items in by_split.items():
        n = len(split_items)
        for i, item in enumerate(split_items):
            compiled = compile_scene_and_prompts(item)
            tier = _assign_prompt_tier(i, n)
            if tier == "tier1_naive":
                prompt_text = compiled["tier1_naive"]
                gen_mode = "text_to_audio"
                generator_id = default_pool[global_idx % len(default_pool)]
            elif tier == "tier2_ecological_matched":
                prompt_text = compiled["tier2_ecological_matched"]
                gen_mode = "text_to_audio"
                generator_id = default_pool[global_idx % len(default_pool)]
            else:
                prompt_text = compiled["tier3_hybrid_inpaint"]
                gen_mode = "inpaint_hybrid"
                generator_id = "stable_audio_3_local" if "stable_audio_3_local" in default_pool else default_pool[global_idx % len(default_pool)]

            digest = hashlib.sha256(f"{split_name}:{item['entry_id']}".encode("utf-8")).hexdigest()[:10]
            pair_id = f"pair_{split_name}_{digest}"
            seed = int(hashlib.sha256(pair_id.encode("utf-8")).hexdigest()[:8], 16) & 0x7FFFFFFF

            specs.append(
                {
                    "matched_pair_id": pair_id,
                    "split": split_name,
                    "real_entry_id": item["entry_id"],
                    "real_audio_path": item["audio_path"],
                    "family_id": item["family_id"],
                    "source_dataset": item["source_dataset"],
                    "contamination_stratum": item["contamination_stratum"],
                    **_source_rights(item),
                    "prompt_tier": tier,
                    "generation_mode": gen_mode,
                    "generator_id": generator_id,
                    "target_generation_duration_s": 14.0,
                    "seed": seed,
                    "compiled_prompt": prompt_text,
                    "all_prompt_variants": {
                        "tier1_naive": compiled["tier1_naive"],
                        "tier2_ecological_matched": compiled["tier2_ecological_matched"],
                        "tier3_hybrid_inpaint": compiled["tier3_hybrid_inpaint"],
                    },
                    "reference_scene_card": compiled["reference_scene_card"],
                }
            )
            global_idx += 1

    return specs


IMPOSSIBLE_ECOLOGY_PROMPTS = [
    "Submerged coral reef snapping shrimp and whale song layered inside a dry high-altitude pine forest windstorm.",
    "Tropical rainforest cicada chorus resonating inside a glacial ice cave with cracking sub-zero frost and desert sand hiss.",
    "Nocturnal marsh frog chorus echoing concurrently with deep ocean hydrophone currents and alpine wind gusts.",
    "Arctic sea-ice creaking and polar wind mixed directly with humid lowland jungle monkey calls and tropical rain.",
    "Desert canyon dry wind whistling through hollow rock alongside underwater dolphin clicks and bubbling kelp beds.",
    "Deep subterranean limestone cave water drips layered seamlessly with high-canopy tropical parrots and ocean surf.",
]


def build_diagnostic_specs(
    curated_real_items: list[dict[str, Any]],
    *,
    n_same_roundtrip: int = 8,
    n_impossible_ecology: int = 6,
    n_procedural: int = 6,
) -> list[dict[str, Any]]:
    """Build quarantined out-of-binary diagnostic control specifications.

    These clips live strictly in ``split='diagnostic'`` and are NEVER scored
    inside primary binary ALI/ASI metrics.
    """
    controls: list[dict[str, Any]] = []

    # 1. SAME autoencoder round-trip codec sensitivity controls (real audio -> SAME encode/decode)
    for idx, item in enumerate(curated_real_items[:n_same_roundtrip]):
        compiled = compile_scene_and_prompts(item)
        cid = f"diag_same_{idx:03d}"
        controls.append(
            {
                "diagnostic_id": cid,
                "split": "diagnostic",
                "source_class": "diagnostic_control",
                "diagnostic_stratum": "sa3_same_roundtrip",
                "matched_pair_id": None,
                "family_id": item["family_id"],
                "source_dataset": item["source_dataset"],
                "source_entry_id": item["entry_id"],
                **_source_rights(item),
                "init_audio_path": item["audio_path"],
                "contamination_stratum": "diagnostic_control",
                "generator_id": "stable_audio_3_local",
                "generation_mode": "same_roundtrip",
                "prompt_tier": "tier4_diagnostic",
                "compiled_prompt": "",
                "target_generation_duration_s": 10.0,
                "seed": 1000 + idx,
                "is_attention_check": False,
                "reference_scene_card": compiled["reference_scene_card"],
            }
        )

    # 2. Impossible ecology epistemic false-ecology probes
    for idx in range(n_impossible_ecology):
        raw_prompt = IMPOSSIBLE_ECOLOGY_PROMPTS[idx % len(IMPOSSIBLE_ECOLOGY_PROMPTS)]
        prompt_text = scrub_prompt_text(raw_prompt, max_chars=MAX_PROMPT_CHARS)
        controls.append(
            {
                "diagnostic_id": f"diag_impossible_{idx:03d}",
                "split": "diagnostic",
                "source_class": "diagnostic_control",
                "diagnostic_stratum": "impossible_ecology",
                "matched_pair_id": None,
                "family_id": f"diag_impossible_fam_{idx:03d}",
                "source_dataset": "algophony_impossible_ecology",
                "source_entry_id": None,
                "init_audio_path": None,
                "contamination_stratum": "diagnostic_control",
                "generator_id": "stable_audio_3_stability_api" if idx % 2 == 0 else "el_sfx",
                "generation_mode": "text_to_audio",
                "prompt_tier": "tier4_diagnostic",
                "compiled_prompt": prompt_text,
                "target_generation_duration_s": 14.0,
                "seed": 2000 + idx,
                "is_attention_check": False,
                "reference_scene_card": _build_reference_scene_card(
                    summary=prompt_text,
                    layers={"biophony": ["contradictory biome species"], "geophony": ["contradictory habitats"], "anthrophony": [], "technophony": []},
                    fg=["ecologically impossible co-occurrence"],
                    bg=["conflicting ambient beds"],
                    perspective="impossible composite",
                    habitat="impossible_ecology",
                ),
            }
        )

    # 3. Procedural sanity floor / human attention-check anchors
    for idx in range(n_procedural):
        provider = "synth_baseline" if idx % 2 == 0 else "spectral_fm"
        controls.append(
            {
                "diagnostic_id": f"diag_proc_{idx:03d}",
                "split": "diagnostic",
                "source_class": "diagnostic_control",
                "diagnostic_stratum": "procedural_anchor",
                "matched_pair_id": None,
                "family_id": f"diag_proc_fam_{idx:03d}",
                "source_dataset": "algophony_procedural_anchor",
                "source_entry_id": None,
                "init_audio_path": None,
                "contamination_stratum": "diagnostic_control",
                "generator_id": provider,
                "generation_mode": "text_to_audio",
                "prompt_tier": "tier4_diagnostic",
                "compiled_prompt": "Procedural sanity control anchor.",
                "target_generation_duration_s": 14.0,
                "seed": 3000 + idx,
                "is_attention_check": True,
                "reference_scene_card": _build_reference_scene_card(
                    summary="Procedural DSP baseline attention check.",
                    layers={"biophony": [], "geophony": [], "anthrophony": [], "technophony": ["procedural oscillator texture"]},
                    fg=["synthetic tones"],
                    bg=["broadband synthetic noise"],
                    perspective="procedural",
                    habitat="procedural_anchor",
                ),
            }
        )

    return controls
