"""Leakage-Free Reference Scene Card & Matched-Prompt Compiler for The Algophony Test.

Compiles Reference Scene Cards + scrubbed Tier 1 (Naive, 20%), Tier 2 (Matched Ecological,
50%, <= 440 chars), Tier 3 (Hybrid Composite, 30%), and quarantined Diagnostic Control specs
(sa3_same_roundtrip, dac_48k_roundtrip, impossible_ecology, procedural_anchor, attention_real)
directly from Acoulogy Foundry's acousmatic_caption + acoustic_caption + DSP metadata — with
ZERO evaluated-LLM circularity!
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
        ap = item.get("acoustic_profile") or {}
        r95 = float(ap.get("rolloff_95_hz") or 0.0)
        b2k8k = float(ap.get("band_2000_8000hz") or 0.0)
        habitat = "submerged coastal ocean environment"
        perspective = "omnidirectional underwater acoustic field"
        if r95 >= 5000.0 or b2k8k >= 0.18:
            # Bright snapping-shrimp reef / broadband underwater hiss regime
            layers["biophony"].append("dense continuous snapping-shrimp crackle and crisp underwater biological clicks")
            layers["geophony"].extend(["broadband bright underwater wave hiss", "steady submerged coastal current"])
            fg.append("continuous high-frequency marine snapping crackle and sparkling bubbles")
            bg.append("broadband bright underwater water-wash and steady current floor")
            naive_prompt = (
                "Bright underwater coral-reef soundscape with continuous crisp snapping-shrimp crackle "
                "and broadband ocean water hiss."
            )
        else:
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

    # Add acousmatic pacing / texture cues extracted from measured acoustic_profile & dsp_summary
    ap = item.get("acoustic_profile") or {}
    dsp = item.get("dsp_summary") or {}
    centroid = dsp.get("spectral_centroid_hz") or dsp.get("centroid_hz")
    onset_rate = dsp.get("onset_rate_hz") or dsp.get("impulse_rate")
    crest_db = dsp.get("crest_factor_db") or dsp.get("crest_db")
    dr_p95_p10 = ap.get("dr_p95_p10_db")
    r95_ap = ap.get("rolloff_95_hz")
    b2k8k_ap = ap.get("band_2000_8000hz")

    texture_bits: list[str] = []
    if isinstance(r95_ap, (int, float)) and isinstance(b2k8k_ap, (int, float)):
        if b2k8k_ap >= 0.30 or r95_ap >= 6500:
            texture_bits.append("crisp bright upper-band detail and airy high-frequency texture")
        elif r95_ap < 3000:
            texture_bits.append("warm low-mid acoustic body with restrained upper frequencies")
        else:
            texture_bits.append("balanced full-midrange natural acoustic body")
    elif isinstance(centroid, (int, float)):
        if centroid < 1200:
            texture_bits.append("warm low-mid tonal weight")
        elif centroid < 3500:
            texture_bits.append("balanced mid-band acoustic body")
        else:
            texture_bits.append("airy high-frequency shimmer and crisp upper detail")
    if isinstance(dr_p95_p10, (int, float)):
        if dr_p95_p10 <= 6.5:
            texture_bits.append("continuous unbroken steady-level ambient density with no silent gaps or sudden swells")
        elif dr_p95_p10 <= 12.0:
            texture_bits.append("steady enveloping ambient bed with natural moderate foreground dynamics")
        else:
            texture_bits.append("distinct spaced foreground events rising cleanly over a quieter open ambient floor")
    elif isinstance(onset_rate, (int, float)):
        if onset_rate < 0.5:
            texture_bits.append("slowly drifting continuous sustain")
        elif onset_rate < 2.5:
            texture_bits.append("sparse irregular intermittent events")
        else:
            texture_bits.append("lively fine-grained rhythmic micro-transients")
    if isinstance(crest_db, (int, float)) and not isinstance(dr_p95_p10, (int, float)):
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
        f"Continuous outdoor soundscape in a {habitat}, blending seamless {', '.join(fg) if fg else 'subtle distant ecological calls'} "
        f"over uninterrupted {', '.join(bg) if bg else 'steady ambient noise floor'} with steady level and no gaps. No music, no speech.",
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


V1_CORE_GENERATORS: tuple[str, ...] = (
    "stable_audio_3_medium",
    "stable_audio_3_small_sfx",
    "moss_sfx_v2_local",
    "tangoflux_local",
)


def _assign_prompt_tier(
    index: int,
    total: int,
    *,
    tier_ratios: tuple[float, float, float] = (0.20, 0.50, 0.30),
) -> str:
    """Deterministic tier allocation (default v1.0-Core: 20% Tier 1, 50% Tier 2, 30% Tier 3)."""
    if total <= 0:
        return "tier2_ecological_matched"
    t1, t2, t3 = tier_ratios
    norm = t1 + t2 + t3
    if norm <= 0:
        raise ValueError("tier_ratios must sum to a positive number.")
    p1 = t1 / norm
    p12 = (t1 + t2) / norm
    frac = index / float(total)
    if frac < p1 - 1e-12:
        return "tier1_naive"
    if frac < p12 - 1e-12:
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
    tier_ratios: tuple[float, float, float] = (0.20, 0.50, 0.30),
) -> list[dict[str, Any]]:
    """Compile matched real<->synthetic pair specifications with balanced tier & generator assignment."""
    default_pool = list(generator_pool) if generator_pool else list(V1_CORE_GENERATORS)
    specs: list[dict[str, Any]] = []
    # Assign tiers per split so every split keeps the target proportions (20% / 50% / 30% for v1.0-Core)
    by_split: dict[str, list[dict[str, Any]]] = {}
    for item in curated_real_items:
        by_split.setdefault(str(item.get("split", "eval_public")), []).append(item)

    for split_name, split_items in by_split.items():
        # Interleave round-robin across sorted source_dataset (sorted by entry_id within each
        # dataset) so every generator & tier receives balanced habitat coverage (matches v1.0-Core).
        by_ds: dict[str, list[dict[str, Any]]] = {}
        for item in split_items:
            by_ds.setdefault(str(item.get("source_dataset") or ""), []).append(item)
        for ds_list in by_ds.values():
            ds_list.sort(key=lambda r: str(r.get("entry_id") or ""))
        ds_keys = sorted(by_ds.keys())
        ordered_items: list[dict[str, Any]] = []
        while any(by_ds[k] for k in ds_keys):
            for k in ds_keys:
                if by_ds[k]:
                    ordered_items.append(by_ds[k].pop(0))

        n = len(ordered_items)
        for i, item in enumerate(ordered_items):
            compiled = compile_scene_and_prompts(item)
            tier = _assign_prompt_tier(i, n, tier_ratios=tier_ratios)
            generator_id = default_pool[i % len(default_pool)]
            if tier == "tier1_naive":
                prompt_text = compiled["tier1_naive"]
                gen_mode = "text_to_audio"
            elif tier == "tier2_ecological_matched":
                prompt_text = compiled["tier2_ecological_matched"]
                gen_mode = "text_to_audio"
            else:
                prompt_text = compiled["tier3_hybrid_inpaint"]
                if generator_id in ("stable_audio_3_local", "stable_audio_3_medium", "stable_audio_3_small_sfx"):
                    gen_mode = "a2a_hybrid"
                else:
                    gen_mode = "rir_hybrid"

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

    return specs


IMPOSSIBLE_ECOLOGY_PROMPTS = [
    "Submerged coral reef snapping shrimp and whale song layered inside a dry high-altitude pine forest windstorm.",
    "Tropical rainforest cicada chorus resonating inside a glacial ice cave with cracking sub-zero frost and desert sand hiss.",
    "Nocturnal marsh frog chorus echoing concurrently with deep ocean hydrophone currents and alpine wind gusts.",
    "Arctic sea-ice creaking and polar wind mixed directly with humid lowland jungle monkey calls and tropical rain.",
    "Desert canyon dry wind whistling through hollow rock alongside underwater dolphin clicks and bubbling kelp beds.",
    "Deep subterranean limestone cave water drips layered seamlessly with high-canopy tropical parrots and ocean surf.",
    "Submerged abyssal hydrothermal vent rumble mixed simultaneously with warm meadow grasshoppers and dry summer thunder.",
    "Dense monsoon rainforest downpour colliding directly with brittle frozen lake cracking and arid steppe wind.",
    "Open-ocean surf breaking directly inside an echoing alpine stone cavern filled with nocturnal tree frogs.",
    "Submerged kelp forest fish grunts layered over dry eucalyptus bushfire crackle and mountain hawk cries.",
]


def build_diagnostic_specs(
    curated_real_items: list[dict[str, Any]],
    *,
    pair_specs: list[dict[str, Any]] | None = None,
    microsound_anchors: list[dict[str, Any]] | None = None,
    attention_real_pool: list[dict[str, Any]] | None = None,
    n_same_roundtrip: int = 8,
    n_dac_roundtrip: int = 0,
    n_impossible_ecology: int = 6,
    n_procedural: int = 6,
    n_attention_real: int = 0,
) -> list[dict[str, Any]]:
    """Build quarantined out-of-binary diagnostic control specifications across all 5 v1.0 strata.

    These clips live strictly in ``split='diagnostic'`` and are NEVER scored
    inside primary binary ALI/ASI metrics. Public diagnostic controls never
    reference private ``test_hidden`` items, and ``attention_real`` controls
    never reuse ``eval_public`` sources.
    """
    controls: list[dict[str, Any]] = []
    pair_by_entry = {
        str(p.get("real_entry_id")): p["matched_pair_id"]
        for p in (pair_specs or [])
        if p.get("real_entry_id") and p.get("split") != "test_hidden"
    }
    public_real = [
        item for item in curated_real_items
        if item.get("split") != "test_hidden" and item.get("source_dataset") != "eme_owned_archive"
    ]
    # Prefer eval_public parents first so sealed codec-subtraction triples align with eval_public
    eval_first = sorted(public_real, key=lambda it: (0 if it.get("split") == "eval_public" else 1, str(it.get("entry_id") or "")))

    # 1. SAME autoencoder round-trip codec sensitivity controls (sealed when derived from eval_public)
    for idx, item in enumerate(eval_first[:n_same_roundtrip]):
        compiled = compile_scene_and_prompts(item)
        cid = f"diag_same_{idx:03d}"
        controls.append(
            {
                "diagnostic_id": cid,
                "split": "diagnostic",
                "source_class": "diagnostic_control",
                "diagnostic_stratum": "sa3_same_roundtrip",
                "parent_split": item.get("split"),
                "matched_pair_id": pair_by_entry.get(str(item.get("entry_id"))),
                "family_id": item["family_id"],
                "source_dataset": item["source_dataset"],
                "source_entry_id": item["entry_id"],
                **_source_rights(item),
                "init_audio_path": item["audio_path"],
                "contamination_stratum": "diagnostic_control",
                "generator_id": "stable_audio_3_medium",
                "generation_mode": "same_roundtrip",
                "prompt_tier": "tier4_diagnostic",
                "compiled_prompt": "",
                "target_generation_duration_s": 10.0,
                "seed": 1000 + idx,
                "is_attention_check": False,
                "attention_expected_class": None,
                "reference_scene_card": compiled["reference_scene_card"],
            }
        )

    # 2. DAC 48 kHz VAE round-trip codec sensitivity controls (sealed when derived from eval_public)
    dac_pool = eval_first[n_same_roundtrip : n_same_roundtrip + n_dac_roundtrip]
    for idx, item in enumerate(dac_pool):
        compiled = compile_scene_and_prompts(item)
        cid = f"diag_dac48k_{idx:03d}"
        controls.append(
            {
                "diagnostic_id": cid,
                "split": "diagnostic",
                "source_class": "diagnostic_control",
                "diagnostic_stratum": "dac_48k_roundtrip",
                "parent_split": item.get("split"),
                "matched_pair_id": pair_by_entry.get(str(item.get("entry_id"))),
                "family_id": item["family_id"],
                "source_dataset": item["source_dataset"],
                "source_entry_id": item["entry_id"],
                **_source_rights(item),
                "init_audio_path": item["audio_path"],
                "contamination_stratum": "diagnostic_control",
                "generator_id": "moss_sfx_v2_local",
                "generation_mode": "dac_48k_roundtrip",
                "prompt_tier": "tier4_diagnostic",
                "compiled_prompt": "",
                "target_generation_duration_s": 10.0,
                "seed": 1500 + idx,
                "is_attention_check": False,
                "attention_expected_class": None,
                "reference_scene_card": compiled["reference_scene_card"],
            }
        )

    # 3. Impossible ecology epistemic false-ecology probes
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
                "license_spdx": "ALGOPHONY-EVAL-ONLY-NON-TRAINING",
                "attribution": "",
                "redistribution_allowed": True,
                "raw_audio_redistributed": True,
                "is_private": False,
                "init_audio_path": None,
                "contamination_stratum": "diagnostic_control",
                "generator_id": V1_CORE_GENERATORS[idx % len(V1_CORE_GENERATORS)],
                "generation_mode": "text_to_audio",
                "prompt_tier": "tier4_diagnostic",
                "compiled_prompt": prompt_text,
                "target_generation_duration_s": 14.0,
                "seed": 2000 + idx,
                "is_attention_check": False,
                "attention_expected_class": None,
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

    # 4. Procedural sanity floor / synthetic attention-check anchors (CC0 microsound + deterministic DSP)
    ms_list = list(microsound_anchors or [])[:n_procedural]
    for idx, ms in enumerate(ms_list):
        controls.append(
            {
                "diagnostic_id": f"diag_microsound_{idx:03d}",
                "split": "diagnostic",
                "source_class": "diagnostic_control",
                "diagnostic_stratum": "procedural_anchor",
                "matched_pair_id": None,
                "family_id": ms["family_id"],
                "source_dataset": ms.get("source_dataset", "acoulogy_microsound_synth_v1"),
                "source_entry_id": ms.get("entry_id"),
                **_source_rights(ms),
                "audio_path": ms["audio_path"],
                "init_audio_path": ms["audio_path"],
                "contamination_stratum": "diagnostic_control",
                "generator_id": "acoulogy_microsound_synth_v1",
                "generation_mode": "passthrough_procedural",
                "prompt_tier": "tier4_diagnostic",
                "compiled_prompt": "CC0 procedural microsound sanity control anchor.",
                "target_generation_duration_s": 10.0,
                "seed": 2500 + idx,
                "is_attention_check": True,
                "attention_expected_class": "synthetic",
                "reference_scene_card": _build_reference_scene_card(
                    summary="Procedural microsound synthesis anchor.",
                    layers={"biophony": [], "geophony": [], "anthrophony": [], "technophony": ["procedural microsound synthesis"]},
                    fg=["procedural granular synthesis"],
                    bg=["synthetic harmonic texture"],
                    perspective="procedural",
                    habitat="procedural_anchor",
                ),
            }
        )
    for idx in range(max(0, n_procedural - len(ms_list))):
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
                "license_spdx": "MIT",
                "attribution": "",
                "redistribution_allowed": True,
                "raw_audio_redistributed": True,
                "is_private": False,
                "init_audio_path": None,
                "contamination_stratum": "diagnostic_control",
                "generator_id": provider,
                "generation_mode": "text_to_audio",
                "prompt_tier": "tier4_diagnostic",
                "compiled_prompt": "Procedural sanity control anchor.",
                "target_generation_duration_s": 14.0,
                "seed": 3000 + idx,
                "is_attention_check": True,
                "attention_expected_class": "synthetic",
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

    # 5. High-consensus real attention-check controls (strictly disjoint from eval_public & test_hidden!)
    if n_attention_real > 0:
        curated_entries = {str(it.get("entry_id")) for it in curated_real_items if it.get("entry_id")}
        curated_eval_hidden_fams = {
            str(it.get("family_id"))
            for it in curated_real_items
            if it.get("split") in ("eval_public", "test_hidden") and it.get("family_id")
        }
        if attention_real_pool is not None:
            attn_candidates = [
                it for it in attention_real_pool
                if it.get("source_dataset") != "eme_owned_archive"
                and str(it.get("entry_id")) not in curated_entries
                and str(it.get("family_id")) not in curated_eval_hidden_fams
            ]
        else:
            # Safe fallback strictly within open dev split (never eval_public or test_hidden!)
            attn_candidates = [
                it for it in public_real
                if it.get("split") == "dev" and str(it.get("family_id")) not in curated_eval_hidden_fams
            ]
        if len(attn_candidates) < n_attention_real:
            raise ValueError(
                f"Insufficient independent attention_real candidates ({len(attn_candidates)} < {n_attention_real}). "
                "Supply a disjoint attention_real_pool so eval_public/test_hidden sources are never reused."
            )
        for idx, item in enumerate(attn_candidates[:n_attention_real]):
            compiled = compile_scene_and_prompts(item)
            controls.append(
                {
                    "diagnostic_id": f"diag_attn_real_{idx:03d}",
                    "split": "diagnostic",
                    "source_class": "diagnostic_control",
                    "diagnostic_stratum": "attention_real",
                    "matched_pair_id": None,
                    "family_id": item["family_id"],
                    "source_dataset": item["source_dataset"],
                    "source_entry_id": item["entry_id"],
                    **_source_rights(item),
                    "audio_path": item["audio_path"],
                    "init_audio_path": item["audio_path"],
                    "contamination_stratum": "diagnostic_control",
                    "generator_id": None,
                    "generation_mode": "passthrough_real",
                    "prompt_tier": "tier4_diagnostic",
                    "compiled_prompt": "",
                    "target_generation_duration_s": 10.0,
                    "seed": 4000 + idx,
                    "is_attention_check": True,
                    "attention_expected_class": "real",
                    "reference_scene_card": compiled["reference_scene_card"],
                }
            )

    return controls
