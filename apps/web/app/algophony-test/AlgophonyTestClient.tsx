"use client";

import { Fragment, useMemo, useState } from "react";
import type {
  AlgophonyTestLeaderboard,
  ContaminationStratum,
  FailureModes,
  getAuditBadge,
  ProviderOpenness,
  Track1ModelEntry,
  Track2GeneratorEntry,
} from "../lib/algophony-test";

type ViewSection = "all" | "track1" | "track2" | "coupled";
type Track1SortKey = "ALI" | "EAI" | "LGI" | "ba" | "auroc" | "fa_bal" | "ece_10" | "stratum";
type Track2SortKey = "ASI" | "IND" | "EWF" | "fool_rate" | "abs_d_prime" | "auroc_human";
type StratumFilter = "all" | ContaminationStratum;

const FAILURE_MODE_META: {
  key: keyof FailureModes;
  label: string;
  color: string;
  short: string;
}[] = [
  { key: "faithful_hit", label: "Faithful Hit", color: "#12b76a", short: "FH" },
  { key: "lucky_confabulation", label: "Lucky Confabulation", color: "#f79009", short: "LC" },
  { key: "self_contradiction", label: "Self-Contradiction", color: "#7c3aed", short: "SC" },
  { key: "coherent_miss", label: "Coherent Miss", color: "#0e7490", short: "CM" },
  { key: "hallucinated_miss", label: "Hallucinated Miss", color: "#f04438", short: "HM" },
  { key: "refusal_or_parse_fail", label: "Refusal / Parse Fail", color: "#475467", short: "RF" },
];

const STRATUM_META: Record<
  StratumFilter,
  { label: string; exposure: string; note: string }
> = {
  all: {
    label: "All Strata (Pooled)",
    exposure: "Balanced primary split",
    note: "Aggregated across all primary real field-recording strata and matched synthetic counterparts.",
  },
  low_exposure_public: {
    label: "low_exposure_public",
    exposure: "Low exposure",
    note: "NOAA SanctSound hydrophones & 2024 ISD Binaural recordings — minimal pretraining overlap.",
  },
  public_bioacoustic_archive: {
    label: "public_bioacoustic_archive",
    exposure: "High (bioacoustic)",
    note: "Colombia NES & Amazon PER soundscapes (BirdSet/BirdCLEF) — flags bioacoustic archive familiarity.",
  },
  freesound_public: {
    label: "freesound_public",
    exposure: "Very high exposure",
    note: "Freesound ecology CC0/CC-BY clips (capped <=25% of eval_public) — directly present in CLAP/WavCaps/Audio-LLM corpora.",
  },
  unseen_private_owned: {
    label: "unseen_private_owned",
    exposure: "Zero exposure (sealed)",
    note: "Unpublished Colombian field recordings (eme_owned_archive) strictly reserved for sealed test_hidden.",
  },
};

function opennessLabel(openness: ProviderOpenness): string {
  const map: Record<ProviderOpenness, string> = {
    open_weights_local: "open weights · local",
    open_code_hosted: "open code · hosted",
    open_source_internal: "open source · control",
    closed_api: "closed API",
  };
  return map[openness] ?? openness;
}

function opennessClass(openness: ProviderOpenness): string {
  switch (openness) {
    case "open_weights_local":
      return "at-pill-open";
    case "open_code_hosted":
      return "at-pill-hosted";
    case "open_source_internal":
      return "at-pill-control";
    case "closed_api":
      return "at-pill-closed";
  }
}

function fmtPct(v: number, digits = 1): string {
  return `${(v * 100).toFixed(digits)}%`;
}

function fmtNum(v: number, digits = 3): string {
  return v.toFixed(digits);
}

function fmtSigned(v: number, digits = 2): string {
  return `${v >= 0 ? "+" : ""}${v.toFixed(digits)}`;
}

function apparatusSummary(m: Track1ModelEntry): string {
  const app = m.akouo_apparatus;
  if (typeof app === "string") {
    return app.trim() || "apparatus n/a";
  }
  const substrate =
    (typeof app.substrate === "string" && app.substrate) ||
    (typeof app.backend === "string" && app.backend) ||
    (typeof app.hf_or_api_id === "string" && app.hf_or_api_id) ||
    "audio-model";
  const sr = app.input_sample_rate_hz
    ? `${(app.input_sample_rate_hz / 1000).toFixed(0)}kHz`
    : "sr n/a";
  const chCount = app.input_channels ?? app.channels;
  const ch = chCount === 1 ? "mono" : chCount === 2 ? "stereo" : "";
  return [substrate, sr, ch].filter(Boolean).join(" · ");
}

function apparatusBlindSpots(m: Track1ModelEntry): string[] {
  const app = m.akouo_apparatus;
  if (typeof app === "string" || !Array.isArray(app.known_blind_spots)) {
    return [];
  }
  return app.known_blind_spots;
}

function PendingStudy({
  coupled = false,
  track1Complete,
}: {
  coupled?: boolean;
  track1Complete: boolean;
}) {
  return (
    <section className="detail-section">
      <h2 className="detail-section-title">
        {coupled ? "Coupled Human–Machine Gap" : "Track 2 · Algophony-Synth"}
      </h2>
      <div className="card at-study-pending">
        <strong>{coupled ? "Awaiting matched ratings" : "Blind listening study pending"}</strong>
        <p>
          {track1Complete && "Track 1 model scoring is complete. "}
          {coupled
            ? "The gap can be measured once people and models have judged the same clips."
            : "Generator scores will appear after listeners rate authenticity, spatial coherence and ecological plausibility."}
        </p>
        <a href="https://sonicfield.org/benchmarks/algophony-test">
          Upcoming Track 2 listening quiz at Sonic Field <span aria-hidden="true">↗</span>
        </a>
      </div>
    </section>
  );
}

export default function AlgophonyTestClient({
  leaderboard,
  badge,
}: {
  leaderboard: AlgophonyTestLeaderboard;
  badge: ReturnType<typeof getAuditBadge>;
}) {
  const [section, setSection] = useState<ViewSection>("all");
  const [stratum, setStratum] = useState<StratumFilter>("all");
  const [t1Sort, setT1Sort] = useState<{ key: Track1SortKey; dir: "asc" | "desc" }>({
    key: "ALI",
    dir: "desc",
  });
  const [t2Sort, setT2Sort] = useState<{ key: Track2SortKey; dir: "asc" | "desc" }>({
    key: "ASI",
    dir: "desc",
  });
  const [expandedModel, setExpandedModel] = useState<string | null>(null);

  const isPreview = badge.tone === "preview";
  const ds = leaderboard.dataset_summary;
  const sc = ds.signal_channel;
  const audit = ds.shortcut_audit;

  const sortedTrack1 = useMemo(() => {
    const list = [...leaderboard.track1_models];
    const mult = t1Sort.dir === "asc" ? 1 : -1;
    list.sort((a, b) => {
      const getVal = (m: Track1ModelEntry): number => {
        if (t1Sort.key === "stratum") {
          if (stratum === "all") return m.auroc;
          return m.strata_auroc[stratum] ?? -1;
        }
        return m[t1Sort.key];
      };
      return (getVal(a) - getVal(b)) * mult;
    });
    return list;
  }, [leaderboard.track1_models, t1Sort, stratum]);

  const sortedTrack2 = useMemo(() => {
    const list = [...leaderboard.track2_generators];
    const mult = t2Sort.dir === "asc" ? 1 : -1;
    list.sort((a, b) => {
      const getVal = (g: Track2GeneratorEntry): number => {
        if (t2Sort.key === "abs_d_prime") return Math.abs(g.d_prime);
        return g[t2Sort.key];
      };
      return (getVal(a) - getVal(b)) * mult;
    });
    return list;
  }, [leaderboard.track2_generators, t2Sort]);

  function toggleT1Sort(key: Track1SortKey) {
    setT1Sort((prev) => {
      if (prev.key === key) {
        return { key, dir: prev.dir === "desc" ? "asc" : "desc" };
      }
      return { key, dir: key === "ece_10" ? "asc" : "desc" };
    });
  }

  function toggleT2Sort(key: Track2SortKey) {
    setT2Sort((prev) => {
      if (prev.key === key) {
        return { key, dir: prev.dir === "desc" ? "asc" : "desc" };
      }
      return { key, dir: key === "abs_d_prime" ? "asc" : "desc" };
    });
  }

  function sortGlyph(active: boolean, dir: "asc" | "desc"): string {
    if (!active) return " ↕";
    return dir === "desc" ? " ↓" : " ↑";
  }

  return (
    <>
      {isPreview && (
        <div className="at-preview-banner" role="alert" data-testid="illustrative-preview-banner">
          <div className="at-preview-banner-badge">ILLUSTRATIVE SCHEMA PREVIEW — NOT LIVE BENCHMARK DATA</div>
          <p className="at-preview-banner-text">
            {leaderboard.preview_notice ||
              "Displayed rows are synthetic archetype stress-tests from the protocol specification validating the patched ALI, EAI, LGI, ASI, and SDT formulas. Mount benchmark/exports/algophony-test-leaderboard.json from an executed evaluation run to inspect live benchmark measurements."}
          </p>
        </div>
      )}

      <section className="bench-hero">
        <div>
          <p className="bench-eyebrow">The Algophony Test · Acousmatic Turing Observatory</p>
          <h1 className="page-title">Dual-Benchmark Observatory</h1>
          <p className="page-subtitle">
            Track 1 tests how audio models distinguish field recordings from generated soundscapes.
            Track 2 asks listeners to judge the same clips in a blind study.
          </p>
          {badge.detail && <p className="at-audit-explanation">{badge.detail}</p>}
        </div>
        <div className="bench-hero-panel">
          <span className={`status-pill at-status-${badge.tone}`}>{badge.label}</span>
          <div className="bench-metadata">
            <div className="bench-metadata-row">
              <span className="bench-metadata-label">Benchmark</span>
              <span className="bench-metadata-value">v{leaderboard.benchmark_version}</span>
            </div>
            <div className="bench-metadata-row">
              <span className="bench-metadata-label">Split</span>
              <span className="bench-metadata-value">{ds.split}</span>
            </div>
            <div className="bench-metadata-row">
              <span className="bench-metadata-label">Primary Pool</span>
              <span className="bench-metadata-value">
                {ds.total_clips} clips ({ds.real_clips}R / {ds.synthetic_clips}S)
              </span>
            </div>
            <div className="bench-metadata-row">
              <span className="bench-metadata-label">Quarantined Diag.</span>
              <span className="bench-metadata-value">{ds.diagnostic_controls} controls</span>
            </div>
            <div className="bench-metadata-row">
              <span className="bench-metadata-label">Schema</span>
              <span className="bench-metadata-value">v{leaderboard.schema_version}</span>
            </div>
          </div>
        </div>
      </section>

      {/* Signal Integrity & Shortcut Audit Strip */}
      <section className="at-audit-strip" aria-label="Signal Integrity and Shortcut Audit">
        <div className="at-audit-header">
          <span className="at-audit-title">Signal Integrity &amp; Shortcut Audit Gate</span>
          <span className="at-channel-spec">
            {(sc.sample_rate_hz / 1000).toFixed(0)} kHz {sc.channels === 1 ? "mono" : `${sc.channels}ch`} ·{" "}
            {sc.duration_s.toFixed(3)}s · {sc.hpf_hz}Hz–{(sc.lpf_hz / 1000).toFixed(0)}kHz · {sc.fade_ms}ms Tukey ·{" "}
            {sc.target_lufs.toFixed(0)} LUFS ({sc.bit_depth}-bit PCM)
          </span>
        </div>
        <div className="at-audit-grid">
          <div className="at-audit-item">
            <div className="at-audit-label">Gate 0 · Container</div>
            <div className="at-audit-val">
              <span
                className={`badge ${
                  audit.gate0_passed === true
                    ? "badge-keep"
                    : audit.gate0_passed === false
                      ? "badge-reject"
                      : "badge-revise"
                }`}
              >
                {audit.gate0_passed === true ? "PASS" : audit.gate0_passed === false ? "FAIL" : "—"}
              </span>
              <span className="at-audit-sub">
                {audit.gate0_header_bytes ?? 44}B RIFF · {audit.gate0_metadata_chunks_found ?? 0} extra chunks
              </span>
            </div>
          </div>
          <div className="at-audit-item">
            <div className="at-audit-label">Gate 1 · Pooled Probe</div>
            <div className="at-audit-val">
              <span
                className={`badge ${
                  audit.gate1_passed === true
                    ? "badge-keep"
                    : audit.gate1_passed === false
                      ? "badge-reject"
                      : "badge-revise"
                }`}
              >
                AUROC {audit.gate1_pooled_auroc != null ? fmtNum(audit.gate1_pooled_auroc) : "—"}
              </span>
              <span className="at-audit-sub">
                BA {audit.gate1_pooled_ba != null ? fmtPct(audit.gate1_pooled_ba) : "—"} (cap ≤{" "}
                {fmtNum(audit.gate1_auroc_threshold ?? 0.58, 2)} / ≤ 55%)
              </span>
            </div>
          </div>
          <div className="at-audit-item">
            <div className="at-audit-label">Gate 1 · Worst Generator</div>
            <div className="at-audit-val">
              <span
                className={`badge ${
                  audit.gate1_worst_generator_auroc == null
                    ? "badge-revise"
                    : audit.gate1_worst_generator_auroc <= (audit.gate1_auroc_threshold ?? 0.58)
                      ? "badge-keep"
                      : "badge-reject"
                }`}
              >
                AUROC {audit.gate1_worst_generator_auroc != null ? fmtNum(audit.gate1_worst_generator_auroc) : "—"}
              </span>
              <span className="at-audit-sub">{audit.gate1_worst_generator ?? "—"}</span>
            </div>
          </div>
          <div className="at-audit-item">
            <div className="at-audit-label">Gate 2 · Maximum cosine similarity</div>
            <div className="at-audit-val">
              <span className={`badge ${audit.gate2_passed === true ? "badge-keep" : audit.gate2_passed === false ? "badge-reject" : "badge-revise"}`}>
                {audit.gate2_passed === true ? "PASS" : audit.gate2_passed === false ? "FAIL" : "PENDING"}
              </span>
              <span className="at-audit-sub">Threshold &lt; 0.92</span>
            </div>
            <dl className="at-similarity">
              <dt>Cross-class</dt>
              <dd>{audit.gate2_max_cross_class_sim != null ? fmtNum(audit.gate2_max_cross_class_sim, 4) : "Unreported"}</dd>
              <dt>Cross-split</dt>
              <dd>{audit.gate2_max_cross_split_sim != null ? fmtNum(audit.gate2_max_cross_split_sim, 4) : "Unreported"}</dd>
            </dl>
          </div>
        </div>
      </section>

      {/* Section Tabs */}
      <div className="obs-tabs" role="tablist" aria-label="Observatory Tracks">
        {(
          [
            ["all", "Unified View"],
            ["track1", `Track 1 · Algophony-Listen (${leaderboard.track1_models.length})`],
            ["track2", `Track 2 · Algophony-Synth (${leaderboard.track2_generators.length})`],
            ["coupled", `Coupled Human–Machine Gap (${leaderboard.coupled_gaps.length})`],
          ] as [ViewSection, string][]
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={section === id}
            className={`obs-tab ${section === id ? "obs-tab-active" : ""}`}
            onClick={() => setSection(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {/* ================= TRACK 1: ALGOPHONY-LISTEN ================= */}
      {(section === "all" || section === "track1") && (
        <section className="detail-section" aria-label="Track 1 Algophony-Listen Leaderboard">
          <div className="at-section-head">
            <div>
              <h2 className="detail-section-title" style={{ marginBottom: 4, borderBottom: "none", paddingBottom: 0 }}>
                Track 1 · Algophony-Listen (Audio Understanding &amp; Epistemic Listening)
              </h2>
              <p className="section-note" style={{ marginTop: 2 }}>
                Co-primary axes <strong>EAI</strong> (Epistemic Authenticity) &amp; <strong>LGI</strong> (Listening Grounding) prevent high-captioning,
                zero-discrimination models from hiding behind unified <strong>ALI</strong>. Click column headers to sort or click any row for full pillar audit.
              </p>
            </div>
          </div>

          {/* Contamination Stratum Toggle */}
          <div className="at-stratum-panel">
            <div className="at-stratum-row">
              <span className="at-stratum-label">Contamination Stratum:</span>
              <div className="filter-bar" style={{ marginBottom: 0 }}>
                {(Object.keys(STRATUM_META) as StratumFilter[]).map((key) => {
                  const count = key === "all" ? ds.real_clips : ds.contamination_strata[key];
                  return (
                    <button
                      key={key}
                      type="button"
                      className={`filter-btn ${stratum === key ? "active" : ""}`}
                      onClick={() => setStratum(key)}
                    >
                      {STRATUM_META[key].label} ({count})
                    </button>
                  );
                })}
              </div>
            </div>
            <div className="at-stratum-note">
              <span className="badge badge-category">{STRATUM_META[stratum].exposure}</span>
              <span>{STRATUM_META[stratum].note}</span>
            </div>
          </div>

          {/* Failure Mode Legend */}
          <div className="at-fm-legend" aria-label="Failure mode legend">
            {FAILURE_MODE_META.map((fm) => (
              <span key={fm.key} className="at-fm-legend-item">
                <span className="at-fm-swatch" style={{ background: fm.color }} />
                {fm.label}
              </span>
            ))}
          </div>

          <div className="card" style={{ overflowX: "auto", padding: 0 }}>
            <table className="data-table at-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Listener Model · Openness · AKOÚŌ Apparatus</th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT1Sort("ALI")}>
                      ALI{sortGlyph(t1Sort.key === "ALI", t1Sort.dir)}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT1Sort("EAI")}>
                      EAI{sortGlyph(t1Sort.key === "EAI", t1Sort.dir)}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT1Sort("LGI")}>
                      LGI{sortGlyph(t1Sort.key === "LGI", t1Sort.dir)}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT1Sort("ba")}>
                      BA{sortGlyph(t1Sort.key === "ba", t1Sort.dir)}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT1Sort("auroc")}>
                      AUROC{sortGlyph(t1Sort.key === "auroc", t1Sort.dir)}
                    </button>
                  </th>
                  {stratum !== "all" && (
                    <th>
                      <button type="button" className="at-sort-btn" onClick={() => toggleT1Sort("stratum")}>
                        Stratum AUROC{sortGlyph(t1Sort.key === "stratum", t1Sort.dir)}
                      </button>
                    </th>
                  )}
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT1Sort("fa_bal")}>
                      FA_bal{sortGlyph(t1Sort.key === "fa_bal", t1Sort.dir)}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT1Sort("ece_10")}>
                      ECE₁₀ ↓{sortGlyph(t1Sort.key === "ece_10", t1Sort.dir)}
                    </button>
                  </th>
                  <th>Failure-Mode Diagnostic Breakdown</th>
                </tr>
              </thead>
              <tbody>
                {sortedTrack1.map((m, idx) => {
                  const stratumVal = stratum === "all" ? null : m.strata_auroc[stratum];
                  const stratumDelta = stratumVal !== null ? stratumVal - m.auroc : null;
                  const isExpanded = expandedModel === m.model_id;
                  return (
                    <Fragment key={m.model_id}>
                      <tr
                        className={`at-clickable-row ${isExpanded ? "at-row-expanded" : ""}`}
                        onClick={() => setExpandedModel(isExpanded ? null : m.model_id)}
                      >
                        <td className="mono-cell">{idx + 1}</td>
                        <td>
                          <div className="at-model-name">{m.model_name}</div>
                          <div className="at-badge-row">
                            <span className={`at-pill ${opennessClass(m.provider_openness)}`}>
                              {opennessLabel(m.provider_openness)}
                            </span>
                            <span className="at-pill at-pill-apparatus" title="Declared AKOÚŌ listening apparatus">
                              {apparatusSummary(m)}
                            </span>
                            {m.refusal_rate > 0 && (
                              <span className="at-pill at-pill-warn">refusal {fmtPct(m.refusal_rate, 0)}</span>
                            )}
                          </div>
                        </td>
                        <td className="mono-cell">
                          <span className="at-score-primary">{m.ALI.toFixed(1)}</span>
                          <div className="at-mini-track">
                            <div className="at-mini-fill" style={{ width: `${Math.min(100, Math.max(0, m.ALI))}%` }} />
                          </div>
                        </td>
                        <td className="mono-cell">
                          <span className={`at-score-axis ${m.EAI <= 5 ? "at-score-zero" : ""}`}>
                            {m.EAI.toFixed(1)}
                          </span>
                        </td>
                        <td className="mono-cell">
                          <span className="at-score-axis">{m.LGI.toFixed(1)}</span>
                        </td>
                        <td className="mono-cell">
                          {fmtPct(m.ba)}
                          <div className="table-note">S_disc {fmtNum(m.s_disc, 2)}</div>
                        </td>
                        <td className="mono-cell">{fmtNum(m.auroc)}</td>
                        {stratum !== "all" && (
                          <td className="mono-cell">
                            {stratumVal !== null ? (
                              <>
                                <strong>{fmtNum(stratumVal)}</strong>
                                {stratumDelta !== null && (
                                  <div
                                    className="table-note"
                                    style={{
                                      color:
                                        stratumDelta > 0.04 &&
                                        (stratum === "freesound_public" || stratum === "public_bioacoustic_archive")
                                          ? "var(--amber)"
                                          : "var(--text-secondary)",
                                    }}
                                  >
                                    {fmtSigned(stratumDelta, 3)} vs pooled
                                  </div>
                                )}
                              </>
                            ) : (
                              <span className="table-note">n/a</span>
                            )}
                          </td>
                        )}
                        <td className="mono-cell">
                          {fmtPct(m.fa_bal)}
                          <div className="table-note">S_faith {fmtNum(m.s_faith, 2)}</div>
                        </td>
                        <td className="mono-cell">
                          {fmtNum(m.ece_10)}
                          <div className="table-note">
                            S_cal {fmtNum(m.s_cal, 2)} · OCE {fmtNum(m.oce, 2)}
                          </div>
                        </td>
                        <td style={{ minWidth: 220 }}>
                          <div
                            className="at-fm-bar"
                            role="img"
                            aria-label={`Failure modes for ${m.model_name}: Faithful Hit ${fmtPct(m.failure_modes.faithful_hit)}, Lucky Confabulation ${fmtPct(m.failure_modes.lucky_confabulation)}, Self-Contradiction ${fmtPct(m.failure_modes.self_contradiction)}, Coherent Miss ${fmtPct(m.failure_modes.coherent_miss)}, Hallucinated Miss ${fmtPct(m.failure_modes.hallucinated_miss)}, Refusal ${fmtPct(m.failure_modes.refusal_or_parse_fail)}`}
                          >
                            {FAILURE_MODE_META.map((fm) => {
                              const pct = m.failure_modes[fm.key] * 100;
                              if (pct <= 0) return null;
                              return (
                                <span
                                  key={fm.key}
                                  className="at-fm-seg"
                                  style={{ width: `${pct}%`, background: fm.color }}
                                  title={`${fm.label}: ${pct.toFixed(1)}%`}
                                />
                              );
                            })}
                          </div>
                          <div className="at-fm-caption">
                            <span>FH {fmtPct(m.failure_modes.faithful_hit, 0)}</span>
                            <span>LC {fmtPct(m.failure_modes.lucky_confabulation, 0)}</span>
                            <span>SC {fmtPct(m.failure_modes.self_contradiction, 0)}</span>
                            <span>CM {fmtPct(m.failure_modes.coherent_miss, 0)}</span>
                          </div>
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr key={`${m.model_id}-detail`} className="at-detail-row">
                          <td colSpan={stratum !== "all" ? 11 : 10}>
                            <div className="at-expanded-grid">
                              <div>
                                <div className="at-expanded-title">Patched Pillar Breakdown</div>
                                <div className="at-kv-list">
                                  <span>S_disc: <strong>{fmtNum(m.s_disc)}</strong></span>
                                  <span>S_prob (BSS+): <strong>{fmtNum(m.s_prob)}</strong> (BS {fmtNum(m.bs, 4)})</span>
                                  <span>S_rel (ECE₁₀): <strong>{fmtNum(m.s_rel)}</strong> (ECE {fmtNum(m.ece_10)})</span>
                                  <span>S_cal: <strong>{fmtNum(m.s_cal)}</strong> · OCE: <strong>{fmtNum(m.oce)}</strong></span>
                                  <span>S_faith: <strong>{fmtNum(m.s_faith)}</strong> (FA_bal {fmtPct(m.fa_bal)})</span>
                                  <span>S_listen: <strong>{fmtNum(m.s_listen)}</strong></span>
                                  <span>
                                    Coverage: <strong>{fmtPct(m.coverage)}</strong> · Refusal:{" "}
                                    <strong>{fmtPct(m.refusal_rate)}</strong> · Order Flip:{" "}
                                    <strong>{m.order_flip_rate !== null ? fmtPct(m.order_flip_rate) : "—"}</strong>
                                  </span>
                                </div>
                              </div>
                              <div>
                                <div className="at-expanded-title">Contamination Strata (AUROC)</div>
                                <div className="at-kv-list">
                                  {(
                                    [
                                      "low_exposure_public",
                                      "public_bioacoustic_archive",
                                      "freesound_public",
                                      "unseen_private_owned",
                                    ] as ContaminationStratum[]
                                  ).map((k) => (
                                    <span key={k}>
                                      {k}: <strong>{m.strata_auroc[k] !== null ? fmtNum(m.strata_auroc[k]!) : "—"}</strong>
                                    </span>
                                  ))}
                                </div>
                              </div>
                              <div>
                                <div className="at-expanded-title">AKOÚŌ Apparatus Blind Spots</div>
                                <div className="at-kv-list">
                                  {apparatusBlindSpots(m).length > 0 ? (
                                    apparatusBlindSpots(m).map((spot) => (
                                      <span key={spot}>• {spot}</span>
                                    ))
                                  ) : (
                                    <span>None declared.</span>
                                  )}
                                </div>
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* ================= TRACK 2: ALGOPHONY-SYNTH ================= */}
      {(section === "all" || section === "track2") && (sortedTrack2.length === 0 ? (
        <PendingStudy track1Complete={!isPreview && sortedTrack1.length > 0} />
      ) : (
        <section className="detail-section" aria-label="Track 2 Algophony-Synth Human Leaderboard">
          <h2 className="detail-section-title">
            Track 2 · Algophony-Synth (Blind Human Indistinguishability &amp; World-Fidelity)
          </h2>
          <p className="section-note" style={{ marginTop: -4, marginBottom: 14 }}>
            Two-sided <strong>IND</strong> peaks strictly at human AUROC = 0.50; blind human <strong>EWF</strong> (spatial coherence + ecological plausibility)
            blocks generic-naturalism shortcuts. Generators with Hautus <strong>d&prime; &lt; −0.25</strong> trigger an explicit{" "}
            <span className="at-badge-hyperreal">HYPER_REAL</span> warning (messy real recordings mistaken for synthetic more often than this generator).
          </p>

          <div className="card" style={{ overflowX: "auto", padding: 0 }}>
            <table className="data-table at-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Generator · Openness · Ratings</th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT2Sort("ASI")}>
                      ASI (95% CI){sortGlyph(t2Sort.key === "ASI", t2Sort.dir)}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT2Sort("IND")}>
                      IND / EWF Split{sortGlyph(t2Sort.key === "IND", t2Sort.dir)}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT2Sort("fool_rate")}>
                      Fool Rate{sortGlyph(t2Sort.key === "fool_rate", t2Sort.dir)}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT2Sort("auroc_human")}>
                      AUROC_H{sortGlyph(t2Sort.key === "auroc_human", t2Sort.dir)}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="at-sort-btn" onClick={() => toggleT2Sort("abs_d_prime")}>
                      SDT d&prime; &amp; c{sortGlyph(t2Sort.key === "abs_d_prime", t2Sort.dir)}
                    </button>
                  </th>
                  <th>Krippendorff α</th>
                  <th>ΔElo (Real=1500)</th>
                </tr>
              </thead>
              <tbody>
                {sortedTrack2.map((g, idx) => (
                  <tr key={`${g.generator_id}-${g.cohort}`} className={g.hyper_real_flag ? "at-row-hyperreal" : undefined}>
                    <td className="mono-cell">{idx + 1}</td>
                    <td>
                      <div className="at-model-name">
                        {g.generator_name}
                        {g.hyper_real_flag && (
                          <span
                            className="at-badge-hyperreal"
                            title="Hyper-Real Paradox: d' < -0.25 (real field recordings judged synthetic more often than this generator)"
                          >
                            HYPER_REAL
                          </span>
                        )}
                      </div>
                      <div className="at-badge-row">
                        <span className={`at-pill ${opennessClass(g.provider_openness)}`}>
                          {opennessLabel(g.provider_openness)}
                        </span>
                        <span className="at-pill at-pill-apparatus">
                          cohort: {g.cohort} · {g.n_clips} clips · {g.n_ratings} ratings
                        </span>
                      </div>
                    </td>
                    <td className="mono-cell" style={{ minWidth: 150 }}>
                      <span className="at-score-primary">{g.ASI.toFixed(1)}</span>
                      <div className="at-ci-track" title={`95% cluster-bootstrap CI: [${g.ci95_asi[0].toFixed(1)}, ${g.ci95_asi[1].toFixed(1)}]`}>
                        <div
                          className="at-ci-range"
                          style={{
                            left: `${Math.max(0, Math.min(100, g.ci95_asi[0]))}%`,
                            width: `${Math.max(2, Math.min(100, g.ci95_asi[1]) - Math.max(0, g.ci95_asi[0]))}%`,
                          }}
                        />
                        <div
                          className="at-ci-dot"
                          style={{ left: `${Math.max(0, Math.min(100, g.ASI))}%` }}
                        />
                      </div>
                      <div className="table-note">
                        [{g.ci95_asi[0].toFixed(1)}, {g.ci95_asi[1].toFixed(1)}]
                      </div>
                    </td>
                    <td className="mono-cell" style={{ minWidth: 170 }}>
                      <div className="at-split-row">
                        <span className="at-split-tag">IND</span>
                        <span className="at-mini-track" style={{ flex: 1 }}>
                          <span className="at-mini-fill at-fill-ind" style={{ width: `${g.IND}%` }} />
                        </span>
                        <span>{g.IND.toFixed(1)}</span>
                      </div>
                      <div className="at-split-row">
                        <span className="at-split-tag">EWF</span>
                        <span className="at-mini-track" style={{ flex: 1 }}>
                          <span className="at-mini-fill at-fill-ewf" style={{ width: `${g.EWF}%` }} />
                        </span>
                        <span>{g.EWF.toFixed(1)}</span>
                      </div>
                    </td>
                    <td className="mono-cell">{fmtPct(g.fool_rate)}</td>
                    <td className="mono-cell">{fmtNum(g.auroc_human)}</td>
                    <td className="mono-cell">
                      <span className={g.hyper_real_flag ? "at-val-hyperreal" : undefined}>
                        d&prime; {fmtSigned(g.d_prime, 3)}
                      </span>
                      <div className="table-note">c {fmtSigned(g.criterion_c, 3)}</div>
                    </td>
                    <td className="mono-cell">
                      {g.krippendorff_alpha !== null ? fmtNum(g.krippendorff_alpha, 2) : "—"}
                    </td>
                    <td className="mono-cell">
                      {g.delta_elo !== null ? (
                        <>
                          {g.delta_elo >= 0 ? `−${g.delta_elo}` : `+${Math.abs(g.delta_elo)}`}
                          <div className="table-note">Elo {g.elo_rating}</div>
                        </>
                      ) : (
                        <span className="table-note">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ))}

      {/* ================= COUPLED HUMAN-VS-MACHINE GAP MATRIX ================= */}
      {(section === "all" || section === "coupled") && (leaderboard.coupled_gaps.length === 0 ? (
        <PendingStudy coupled track1Complete={!isPreview && sortedTrack1.length > 0} />
      ) : (
        <section className="detail-section" aria-label="Coupled Human vs Machine Gap Matrix">
          <h2 className="detail-section-title">
            Coupled Human-vs-Machine Perceptual Gap Matrix (Identical D_coupled Stimuli)
          </h2>
          <p className="section-note" style={{ marginTop: -4, marginBottom: 14 }}>
            Positive <strong>Δd&prime;_H-M</strong> indicates a <strong>Human Advantage</strong> (humans spot ecological or causal falsity missed by the model);
            negative values indicate a <strong>Machine Advantage</strong> (cross-checked against Gate 1 shortcut probes).
            Item correlation <strong>ρ_H-M &lt; 0.30</strong> flags <strong>Perceptual Orthogonalization</strong> — humans and AI relying on disjoint acoustic tells.
          </p>

          <div className="card" style={{ overflowX: "auto", padding: 0 }}>
            <table className="data-table at-table">
              <thead>
                <tr>
                  <th>Listener Model × Generator</th>
                  <th>Cohort</th>
                  <th>Δd&prime;_H-M (Sensitivity Gap)</th>
                  <th>ΔAUROC_H-M</th>
                  <th>Item Corr. ρ_H-M</th>
                  <th>Cue Divergence JSD</th>
                  <th>Expertise Gap Δd&prime;_exp-gen</th>
                  <th>Self-Recog. Δ_self</th>
                </tr>
              </thead>
              <tbody>
                {leaderboard.coupled_gaps.map((gap) => {
                  const orthogonal = gap.item_spearman_rho !== null && gap.item_spearman_rho < 0.3;
                  const barWidth = Math.min(50, Math.abs(gap.delta_d_prime_hm) * 32);
                  const humanAdv = gap.delta_d_prime_hm >= 0;
                  return (
                    <tr key={`${gap.model_id}-${gap.generator_id}-${gap.human_cohort}`}>
                      <td>
                        <div className="at-model-name">{gap.model_name}</div>
                        <div className="table-note">vs. {gap.generator_name}</div>
                      </td>
                      <td>
                        <span className="badge badge-category">{gap.human_cohort}</span>
                      </td>
                      <td className="mono-cell" style={{ minWidth: 190 }}>
                        <div className="at-diverge-wrap">
                          <span className="at-diverge-num">{fmtSigned(gap.delta_d_prime_hm, 2)}</span>
                          <div className="at-diverge-track" aria-hidden="true">
                            <div className="at-diverge-mid" />
                            <div
                              className={`at-diverge-bar ${humanAdv ? "at-diverge-human" : "at-diverge-machine"}`}
                              style={
                                humanAdv
                                  ? { left: "50%", width: `${barWidth}%` }
                                  : { right: "50%", width: `${barWidth}%` }
                              }
                            />
                          </div>
                        </div>
                        <div className="table-note">
                          {humanAdv ? "Human advantage" : "Machine advantage"}
                        </div>
                      </td>
                      <td className="mono-cell">{fmtSigned(gap.delta_auroc_hm, 2)}</td>
                      <td className="mono-cell">
                        <strong>{gap.item_spearman_rho !== null ? fmtNum(gap.item_spearman_rho, 2) : "—"}</strong>
                        {orthogonal && (
                          <div>
                            <span className="at-badge-ortho">Perceptual Orthogonalization</span>
                          </div>
                        )}
                      </td>
                      <td className="mono-cell" style={{ minWidth: 130 }}>
                        {gap.cue_jsd !== null ? (
                          <>
                            {fmtNum(gap.cue_jsd, 2)}
                            <div className="at-mini-track" style={{ marginTop: 4 }}>
                              <div
                                className="at-mini-fill at-fill-jsd"
                                style={{ width: `${Math.min(100, gap.cue_jsd * 100)}%` }}
                              />
                            </div>
                          </>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="mono-cell">
                        {gap.expertise_gap_d_prime !== null ? fmtSigned(gap.expertise_gap_d_prime, 2) : "—"}
                      </td>
                      <td className="mono-cell">
                        {gap.self_recognition_delta !== null ? (
                          fmtSigned(gap.self_recognition_delta, 2)
                        ) : (
                          <span className="table-note">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      ))}
    </>
  );
}
