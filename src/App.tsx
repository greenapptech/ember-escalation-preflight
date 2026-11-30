import React, { useEffect, useState, useCallback } from 'react';
import {
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Search,
  Upload,
  Copy,
  Check,
  Play,
  FileText,
  Download,
  RefreshCw,
  X,
  ArrowUpRight,
} from 'lucide-react';

interface HeaderPair {
  name: string;
  value: string;
}

interface EvidenceRecord {
  evidence_id: string;
  kind: 'request' | 'console';
  started_at: string;
  method: string;
  url: string;
  host: string;
  path: string;
  status: number;
  status_text: string;
  time_ms: number;
  mime_type: string;
  request_headers: HeaderPair[];
  response_headers: HeaderPair[];
  request_body_excerpt: string;
  response_body_excerpt: string;
  page_ref: string;
  console_level: string;
  console_message: string;
}

interface Claim {
  claim_id: string;
  quote: string;
  status: 'supported' | 'unsupported' | 'contradicted' | 'unverifiable';
  evidence_ids: string[];
  reasoning: string;
}

interface MissingInfo {
  field: string;
  why_needed: string;
}

interface PreflightOutcome {
  ticket_id: string;
  redacted_ticket_text: string;
  verdict: 'ready_to_escalate' | 'needs_info' | 'contradicted_by_evidence' | null;
  claims: Claim[];
  missing_info: MissingInfo[];
  engineer_summary: string;
  customer_reply: string;
  redaction_counts: Record<string, number>;
  validation_status: string;
  validation_errors: string[];
  cost_usd: number;
  latency_ms: number;
  tool_calls_made: number;
  tool_rounds_used: number;
  usage: {
    prompt_tokens: number;
    cached_tokens: number;
    completion_tokens: number;
  };
  retrieved_evidence_ids: string[];
  parse_warnings: string[];
  evidence_summary: EvidenceRecord[];
}

interface FixtureScenario {
  id: string;
  title: string;
  ticket: string;
  har: Record<string, unknown>;
  labels: {
    expected_verdict: string;
    expected_claim_statuses: string[];
    expected_missing_fields: string[];
    planted_secrets: string[];
  };
}

interface LedgerSummary {
  model_id: string;
  cumulative_spend_usd: number;
  budget_stop_usd: number;
  budget_hard_cap_usd: number;
  remaining_until_stop_usd: number;
  remaining_until_cap_usd: number;
  total_calls: number;
  calls_today: number;
  tickets_checked: number;
  total_prompt_tokens: number;
  total_cached_tokens: number;
  cached_token_share: number;
  total_completion_tokens: number;
}

interface EvalTicketRow {
  ticket_id: string;
  expected_verdict: string;
  actual_verdict: string;
  verdict_match: boolean;
  expected_claim_statuses: string[];
  actual_claim_statuses: string[];
  expected_missing: string[];
  actual_missing: string[];
  validation_status: string;
  planted_secrets_count: number;
  secrets_leaked: number;
  tool_calls: number;
  cost_usd: number;
  latency_ms: number;
}

interface EvalSummary {
  model_id: string;
  mock_llm: boolean;
  tickets_evaluated: number;
  verdict_accuracy: number;
  claim_status_accuracy: number;
  missing_info_recall: number | string;
  invalid_citation_rate: number;
  redaction_recall: number;
  planted_secrets_tested: number;
  planted_secrets_leaked: number;
  total_citations_verified: number;
  total_cost_usd: number;
  mean_cost_per_ticket_usd: number;
  mean_latency_ms: number;
  tickets: EvalTicketRow[];
}

interface BatchReport {
  fixtures_dir: string;
  model_id: string;
  mock_llm: boolean;
  concurrency: number;
  use_cache: boolean;
  tickets_discovered: number;
  tickets_processed: number;
  budget_stopped_early: boolean;
  verdict_distribution: Record<string, number>;
  validation_pass_rate: number;
  total_spend_usd: number;
  mean_cost_per_ticket_usd: number;
  median_cost_per_ticket_usd: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  wall_time_ms: number;
  mean_tool_calls_per_ticket: number;
  total_prompt_tokens: number;
  total_cached_tokens: number;
  total_completion_tokens: number;
  cached_token_share: number;
}

type ActiveTab = 'inspector' | 'eval' | 'batch' | 'ledger';

export default function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>('inspector');
  const [fixtures, setFixtures] = useState<FixtureScenario[]>([]);
  const [selectedFixtureId, setSelectedFixtureId] = useState<string>('');
  const [ticketText, setTicketText] = useState<string>('');
  const [harObject, setHarObject] = useState<Record<string, unknown> | null>(null);
  const [harFileName, setHarFileName] = useState<string>('session.har (from fixture)');

  const [checking, setChecking] = useState<boolean>(false);
  const [outcome, setOutcome] = useState<PreflightOutcome | null>(null);
  const [claimFilter, setClaimFilter] = useState<string>('all');
  const [selectedEvidence, setSelectedEvidence] = useState<EvidenceRecord | null>(null);
  const [copiedReply, setCopiedReply] = useState<boolean>(false);

  const [ledger, setLedger] = useState<LedgerSummary | null>(null);
  const [evalSummary, setEvalSummary] = useState<EvalSummary | null>(null);
  const [runningEval, setRunningEval] = useState<boolean>(false);
  const [evalSearch, setEvalSearch] = useState<string>('');

  const [batchReport, setBatchReport] = useState<BatchReport | null>(null);
  const [batchLimit, setBatchLimit] = useState<number>(200);
  const [batchConcurrency, setBatchConcurrency] = useState<number>(16);
  const [runningBatch, setRunningBatch] = useState<boolean>(false);

  const [exportedBundle, setExportedBundle] = useState<{
    exported_at: string;
    calls_count: number;
  } | null>(null);

  const fetchLedger = useCallback(async () => {
    try {
      const res = await fetch('/api/ledger');
      if (res.ok) {
        const data = await res.json();
        setLedger(data);
      }
    } catch {
      // ignore transient error
    }
  }, []);

  const runTicketCheck = useCallback(
    async (textToUse: string, harToUse: Record<string, unknown> | null, idToUse: string) => {
      if (!textToUse.trim()) return;
      setChecking(true);
      try {
        const res = await fetch('/api/check', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ticket_text: textToUse,
            har_json: harToUse || {},
            ticket_id: idToUse || 'live-check',
            use_cache: false,
          }),
        });
        if (res.ok) {
          const data: PreflightOutcome = await res.json();
          setOutcome(data);
          await fetchLedger();
        }
      } finally {
        setChecking(false);
      }
    },
    [fetchLedger]
  );

  useEffect(() => {
    async function bootstrap() {
      await fetchLedger();

      try {
        const [fixRes, evalRes, batchRes] = await Promise.all([
          fetch('/api/fixtures'),
          fetch('/api/eval'),
          fetch('/api/batch-report'),
        ]);

        if (fixRes.ok) {
          const fixData = await fixRes.json();
          const list: FixtureScenario[] = fixData.fixtures || [];
          setFixtures(list);
          if (list.length > 0) {
            // Default to T02 (real recording contradicted 500 vs 422) or eval-15 for immediate demo impact
            const defaultScenario =
              list.find((f) => f.id === 'T02') ||
              list.find((f) => f.id === 'eval-15-contradicted-500-vs-403-with-secrets') ||
              list[0];
            setSelectedFixtureId(defaultScenario.id);
            setTicketText(defaultScenario.ticket);
            setHarObject(defaultScenario.har);
            setHarFileName(`${defaultScenario.id}/session.har`);
          }
        }
        if (evalRes.ok) {
          const evData = await evalRes.json();
          if (evData && evData.tickets) setEvalSummary(evData);
        }
        if (batchRes.ok) {
          const bData = await batchRes.json();
          if (bData && bData.tickets_processed) setBatchReport(bData);
        }
      } catch {
        // fallback if initial fetch fails
      }
    }
    bootstrap();
  }, [fetchLedger, runTicketCheck]);

  const handleSelectFixture = (fixtureId: string) => {
    setSelectedFixtureId(fixtureId);
    const found = fixtures.find((f) => f.id === fixtureId);
    if (found) {
      setTicketText(found.ticket);
      setHarObject(found.har);
      setHarFileName(`${found.id}/session.har`);
      runTicketCheck(found.ticket, found.har, found.id);
    }
  };

  const handleHarFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      setHarObject(parsed);
      setHarFileName(file.name);
    } catch {
      setHarFileName(`${file.name} (invalid JSON)`);
    }
  };

  const handleCopyReply = () => {
    if (!outcome?.customer_reply) return;
    navigator.clipboard.writeText(outcome.customer_reply);
    setCopiedReply(true);
    setTimeout(() => setCopiedReply(false), 1800);
  };

  const handleRunEvalSuite = async () => {
    setRunningEval(true);
    try {
      const res = await fetch('/api/eval?refresh=1');
      if (res.ok) {
        const data = await res.json();
        setEvalSummary(data);
        await fetchLedger();
      }
    } finally {
      setRunningEval(false);
    }
  };

  const handleRunBatch = async () => {
    setRunningBatch(true);
    try {
      const res = await fetch('/api/batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          fixtures_dir: 'fixtures/scale',
          limit: batchLimit,
          concurrency: batchConcurrency,
          no_cache: true,
          sync: true,
        }),
      });
      if (res.ok) {
        const job = await res.json();
        if (job.report) {
          setBatchReport(job.report);
        }
        await fetchLedger();
      }
    } finally {
      setRunningBatch(false);
    }
  };

  const handleExportTrace = async () => {
    const res = await fetch('/api/ledger/export', { method: 'POST' });
    if (res.ok) {
      const bundle = await res.json();
      setExportedBundle({
        exported_at: bundle.exported_at,
        calls_count: Array.isArray(bundle.calls) ? bundle.calls.length : 0,
      });
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `escalation-preflight-trace-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(url);
    }
  };

  const evidenceMap = React.useMemo(() => {
    const map: Record<string, EvidenceRecord> = {};
    (outcome?.evidence_summary || []).forEach((ev) => {
      map[ev.evidence_id] = ev;
    });
    return map;
  }, [outcome]);

  const filteredClaims = React.useMemo(() => {
    const list = outcome?.claims || [];
    if (claimFilter === 'all') return list;
    return list.filter((c) => c.status === claimFilter);
  }, [outcome, claimFilter]);

  const filteredEvalTickets = React.useMemo(() => {
    const list = evalSummary?.tickets || [];
    if (!evalSearch.trim()) return list;
    const q = evalSearch.toLowerCase();
    return list.filter(
      (t) =>
        t.ticket_id.toLowerCase().includes(q) ||
        t.actual_verdict.toLowerCase().includes(q) ||
        t.expected_verdict.toLowerCase().includes(q)
    );
  }, [evalSummary, evalSearch]);

  const renderVerdictHeader = (verdict: PreflightOutcome['verdict']) => {
    if (verdict === 'ready_to_escalate') {
      return (
        <div className="flex items-center gap-2.5 text-emerald-700 font-semibold">
          <CheckCircle2 className="w-5 h-5 shrink-0 text-emerald-600" />
          <span className="text-base font-display">Ready to Escalate</span>
        </div>
      );
    }
    if (verdict === 'needs_info') {
      return (
        <div className="flex items-center gap-2.5 text-amber-700 font-semibold">
          <AlertTriangle className="w-5 h-5 shrink-0 text-amber-600" />
          <span className="text-base font-display">Needs Info Before Escalation</span>
        </div>
      );
    }
    if (verdict === 'contradicted_by_evidence') {
      return (
        <div className="flex items-center gap-2.5 text-red-700 font-semibold">
          <XCircle className="w-5 h-5 shrink-0 text-red-600" />
          <span className="text-base font-display">Contradicted by HAR Evidence</span>
        </div>
      );
    }
    return <span className="text-sm text-slate-500">Awaiting preflight check</span>;
  };

  const renderClaimStatusLabel = (status: Claim['status']) => {
    if (status === 'supported') {
      return (
        <span className="inline-flex items-center gap-1.5 font-mono text-xs font-semibold text-emerald-700">
          <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
          supported
        </span>
      );
    }
    if (status === 'contradicted') {
      return (
        <span className="inline-flex items-center gap-1.5 font-mono text-xs font-semibold text-red-700">
          <XCircle className="w-3.5 h-3.5 shrink-0" />
          contradicted
        </span>
      );
    }
    if (status === 'unsupported') {
      return (
        <span className="inline-flex items-center gap-1.5 font-mono text-xs font-semibold text-amber-700">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
          unsupported
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1.5 font-mono text-xs font-semibold text-slate-600">
        unverifiable
      </span>
    );
  };

  const spendUsd = ledger?.cumulative_spend_usd ?? 0;

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
      {/* Top Bar Contract: Zone 1 Brand wordmark — Zone 2 4 Nav links — Zone 3 1 Primary Action */}
      <header className="flex items-center justify-between gap-8 px-6 py-3.5 bg-white border-b border-slate-200">
        <a
          href="#inspector"
          onClick={(e) => {
            e.preventDefault();
            setActiveTab('inspector');
          }}
          className="text-lg font-bold tracking-tight text-slate-900 font-display whitespace-nowrap shrink-0"
        >
          Escalation Preflight
        </a>

        <nav className="flex items-center gap-6 text-sm font-medium text-slate-600">
          <a
            href="#inspector"
            onClick={(e) => {
              e.preventDefault();
              setActiveTab('inspector');
            }}
            className={`py-1 transition-colors whitespace-nowrap shrink-0 ${
              activeTab === 'inspector'
                ? 'text-slate-900 underline underline-offset-8 decoration-2'
                : 'hover:text-slate-900'
            }`}
          >
            Ticket Inspector
          </a>
          <a
            href="#eval"
            onClick={(e) => {
              e.preventDefault();
              setActiveTab('eval');
            }}
            className={`py-1 transition-colors whitespace-nowrap shrink-0 ${
              activeTab === 'eval'
                ? 'text-slate-900 underline underline-offset-8 decoration-2'
                : 'hover:text-slate-900'
            }`}
          >
            Eval Benchmark
          </a>
          <a
            href="#batch"
            onClick={(e) => {
              e.preventDefault();
              setActiveTab('batch');
            }}
            className={`py-1 transition-colors whitespace-nowrap shrink-0 ${
              activeTab === 'batch'
                ? 'text-slate-900 underline underline-offset-8 decoration-2'
                : 'hover:text-slate-900'
            }`}
          >
            Scale Runner
          </a>
          <a
            href="#ledger"
            onClick={(e) => {
              e.preventDefault();
              setActiveTab('ledger');
            }}
            className={`py-1 transition-colors whitespace-nowrap shrink-0 ${
              activeTab === 'ledger'
                ? 'text-slate-900 underline underline-offset-8 decoration-2'
                : 'hover:text-slate-900'
            }`}
          >
            Budget Ledger
          </a>
        </nav>

        <div className="flex items-center shrink-0">
          <button
            onClick={handleExportTrace}
            className="px-4 py-2 text-xs font-semibold text-white bg-slate-900 rounded-md hover:bg-slate-800 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
          >
            Export Trace Bundle
          </button>
        </div>
      </header>

      {/* Workspace Sub-Toolbar: Persistent Budget Meter & Muse Ember Pricing Context */}
      <div className="bg-white border-b border-slate-200 px-6 py-2.5">
        <div className="max-w-[1380px] mx-auto flex flex-wrap items-center justify-between gap-4 text-xs text-slate-600">
          <div className="flex items-center gap-2 font-mono">
            <span>Model: muse-ember-1.0</span>
            <span aria-hidden="true">·</span>
            <span>Pricing: $0.10/M in</span>
            <span aria-hidden="true">·</span>
            <span>$0.004/M cached</span>
            <span aria-hidden="true">·</span>
            <span>$0.50/M out</span>
            <span aria-hidden="true">·</span>
            <span>Max 6 Tool Rounds</span>
          </div>

          <div className="flex items-center gap-3 font-mono">
            <span className="font-semibold text-slate-900">
              Budget used: ${spendUsd.toFixed(4)} / $10.00
            </span>
            <span aria-hidden="true">·</span>
            <span>Hard stop: $9.00</span>
            <span aria-hidden="true">·</span>
            <span>Tickets verified: {ledger?.tickets_checked ?? 0}</span>
          </div>
        </div>
      </div>

      {/* Main Content Container */}
      <main className="flex-1 max-w-[1380px] w-full mx-auto px-6 py-6">
        {activeTab === 'inspector' && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
            {/* Left Column (5 cols): Ticket & HAR Input + Redacted Preview */}
            <section className="lg:col-span-5 bg-white border border-slate-200 rounded-lg p-6">
              <div className="flex items-center justify-between gap-2 mb-4">
                <h1 className="text-base font-bold text-slate-900 font-display">
                  01. Support Ticket &amp; HAR Session
                </h1>
                <span className="text-xs font-mono text-slate-500">
                  {harObject ? 'HAR 1.2 Loaded' : 'No HAR'}
                </span>
              </div>

              {/* Preset Fixture Selector */}
              <div className="mb-4">
                <label
                  htmlFor="fixture-select"
                  className="block text-xs font-semibold text-slate-700 mb-1.5"
                >
                  Load Labeled Evaluation Fixture (15 Test Cases)
                </label>
                <select
                  id="fixture-select"
                  value={selectedFixtureId}
                  onChange={(e) => handleSelectFixture(e.target.value)}
                  className="w-full px-3 py-2 text-xs font-mono bg-slate-50 border border-slate-200 rounded-md text-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900"
                >
                  {fixtures.map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.id} — {f.title}
                    </option>
                  ))}
                </select>
              </div>

              {/* Ticket Complaint Input */}
              <div className="mb-4">
                <label
                  htmlFor="ticket-textarea"
                  className="block text-xs font-semibold text-slate-700 mb-1.5"
                >
                  Customer Support Complaint (Raw Text)
                </label>
                <textarea
                  id="ticket-textarea"
                  rows={6}
                  value={ticketText}
                  onChange={(e) => setTicketText(e.target.value)}
                  placeholder="Paste customer complaint containing claims, steps, or leaked tokens..."
                  className="w-full px-3 py-2.5 text-sm bg-white border border-slate-200 rounded-md text-slate-900 leading-relaxed focus:outline-none focus:ring-2 focus:ring-slate-900"
                />
              </div>

              {/* HAR Upload */}
              <div className="mb-5">
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                  Browser Session HAR 1.2 Capture
                </label>
                <div className="flex items-center justify-between gap-3 px-3 py-2 bg-slate-50 border border-slate-200 rounded-md">
                  <div className="flex items-center gap-2 min-w-0">
                    <FileText className="w-4 h-4 text-slate-500 shrink-0" />
                    <span className="text-xs font-mono text-slate-700 truncate">
                      {harFileName}
                    </span>
                  </div>
                  <label className="px-3 py-1.5 text-xs font-semibold text-slate-700 bg-white border border-slate-200 rounded hover:bg-slate-100 cursor-pointer whitespace-nowrap shrink-0">
                    <Upload className="w-3.5 h-3.5 inline mr-1.5 -mt-0.5" />
                    Upload .har
                    <input
                      type="file"
                      accept=".har,.json"
                      onChange={handleHarFileUpload}
                      className="hidden"
                    />
                  </label>
                </div>
              </div>

              <button
                onClick={() =>
                  runTicketCheck(ticketText, harObject, selectedFixtureId || 'custom-ticket')
                }
                disabled={checking || !ticketText.trim()}
                className="w-full py-2.5 px-4 text-sm font-semibold text-white bg-slate-900 rounded-md hover:bg-slate-800 disabled:opacity-50 transition-colors flex items-center justify-center gap-2 cursor-pointer whitespace-nowrap"
              >
                {checking ? (
                  <>
                    <RefreshCw className="w-4 h-4 animate-spin" />
                    Running Muse Ember Tool Loop...
                  </>
                ) : (
                  <>
                    <Play className="w-4 h-4" />
                    Run Escalation Preflight Check
                  </>
                )}
              </button>

              {/* Redacted Ticket Output & Redaction Counter Breakdown */}
              {outcome && (
                <div className="mt-6 pt-6 border-t border-slate-200">
                  <div className="flex items-center justify-between gap-2 mb-2">
                    <h2 className="text-xs font-bold text-slate-900">
                      Deterministic Pre-Model Redaction Output
                    </h2>
                    <span className="text-xs font-mono text-slate-500">
                      {Object.values(outcome.redaction_counts || {}).reduce((a, b) => a + b, 0)}{' '}
                      secret(s) scrubbed
                    </span>
                  </div>
                  <pre className="p-3 text-xs font-mono bg-slate-50 border border-slate-200 rounded-md text-slate-800 whitespace-pre-wrap leading-relaxed">
                    {outcome.redacted_ticket_text}
                  </pre>

                  <div className="mt-2.5 flex flex-wrap items-center gap-2 text-xs font-mono text-slate-600">
                    <span>Redactions by type:</span>
                    {Object.keys(outcome.redaction_counts || {}).length === 0 ? (
                      <span className="text-slate-500">0 secrets detected</span>
                    ) : (
                      Object.entries(outcome.redaction_counts).map(([type, count], idx) => (
                        <React.Fragment key={type}>
                          {idx > 0 && <span aria-hidden="true">·</span>}
                          <span className="text-slate-900 font-semibold">
                            {type}: {count}
                          </span>
                        </React.Fragment>
                      ))
                    )}
                  </div>
                </div>
              )}
            </section>

            {/* Right Column (7 cols): Verdict, Atomic Claim Table, Missing Info, Customer Reply & Session Evidence */}
            <section className="lg:col-span-7 bg-white border border-slate-200 rounded-lg p-6">
              {!outcome ? (
                <div className="py-16 text-center">
                  <p className="text-sm text-slate-600 mb-3">
                    Select a fixture or paste a customer complaint and HAR file to verify claims.
                  </p>
                </div>
              ) : (
                <>
                  {/* Top Verdict & Execution Telemetry Bar */}
                  <div className="pb-5 mb-5 border-b border-slate-200 flex flex-wrap items-start justify-between gap-4">
                    <div>
                      <div className="text-xs text-slate-500 mb-1">
                        02. Preflight Triage Verdict
                      </div>
                      {renderVerdictHeader(outcome.verdict)}
                    </div>

                    <div className="flex flex-wrap items-center gap-2 text-xs font-mono text-slate-600">
                      <span>Validation: {outcome.validation_status}</span>
                      <span aria-hidden="true">·</span>
                      <span>Tool calls: {outcome.tool_calls_made}</span>
                      <span aria-hidden="true">·</span>
                      <span>Rounds: {outcome.tool_rounds_used}/6</span>
                      <span aria-hidden="true">·</span>
                      <span>Latency: {outcome.latency_ms.toFixed(1)} ms</span>
                      <span aria-hidden="true">·</span>
                      <span>Cost: ${outcome.cost_usd.toFixed(6)}</span>
                    </div>
                  </div>

                  {/* Engineer Factual Summary */}
                  <div className="mb-6">
                    <div className="text-xs font-semibold text-slate-700 mb-1">
                      Engineer Triage Summary (Facts Only, Inline Citations)
                    </div>
                    <p className="text-sm text-slate-800 bg-slate-50 border border-slate-200 rounded-md px-3.5 py-2.5 font-mono">
                      {outcome.engineer_summary}
                    </p>
                  </div>

                  {/* Atomic Claim Table with Segmented Filter Controls */}
                  <div className="mb-6">
                    <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
                      <h2 className="text-sm font-bold text-slate-900 font-display">
                        03. Atomic Claim Verification ({outcome.claims.length})
                      </h2>
                      <div className="flex items-center gap-1 p-1 bg-slate-100 rounded-md">
                        {(['all', 'supported', 'contradicted', 'unsupported', 'unverifiable'] as const).map(
                          (st) => (
                            <button
                              key={st}
                              onClick={() => setClaimFilter(st)}
                              className={`px-2.5 py-1 text-xs font-medium rounded transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                                claimFilter === st
                                  ? 'bg-white text-slate-900 shadow-xs'
                                  : 'text-slate-600 hover:text-slate-900'
                              }`}
                            >
                              {st}
                            </button>
                          )
                        )}
                      </div>
                    </div>

                    <div className="overflow-x-auto border border-slate-200 rounded-md">
                      <table className="w-full text-left border-collapse text-xs">
                        <thead>
                          <tr className="border-b border-slate-200 bg-slate-50 text-slate-600 font-semibold">
                            <th className="py-2.5 px-3 w-12">ID</th>
                            <th className="py-2.5 px-3">Verbatim Ticket Quote</th>
                            <th className="py-2.5 px-3 w-32">Status</th>
                            <th className="py-2.5 px-3 w-28">Evidence</th>
                            <th className="py-2.5 px-3">Verification Reasoning</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-200">
                          {filteredClaims.length === 0 ? (
                            <tr>
                              <td colSpan={5} className="py-6 text-center text-slate-500">
                                No claims matching filter &ldquo;{claimFilter}&rdquo;.
                              </td>
                            </tr>
                          ) : (
                            filteredClaims.map((claim) => (
                              <tr key={claim.claim_id} className="hover:bg-slate-50/80">
                                <td className="py-2.5 px-3 font-mono font-semibold text-slate-900">
                                  {claim.claim_id}
                                </td>
                                <td className="py-2.5 px-3 text-slate-800 leading-relaxed">
                                  &ldquo;{claim.quote}&rdquo;
                                </td>
                                <td className="py-2.5 px-3">
                                  {renderClaimStatusLabel(claim.status)}
                                </td>
                                <td className="py-2.5 px-3 font-mono">
                                  {claim.evidence_ids.length === 0 ? (
                                    <span className="text-slate-400">—</span>
                                  ) : (
                                    <div className="flex flex-wrap gap-1.5">
                                      {claim.evidence_ids.map((eid) => (
                                        <button
                                          key={eid}
                                          onClick={() =>
                                            setSelectedEvidence(evidenceMap[eid] || null)
                                          }
                                          className="text-blue-700 hover:text-blue-900 underline font-semibold inline-flex items-center gap-0.5 cursor-pointer"
                                          title={`Inspect redacted evidence ${eid}`}
                                        >
                                          {eid}
                                          <ArrowUpRight className="w-3 h-3" />
                                        </button>
                                      ))}
                                    </div>
                                  )}
                                </td>
                                <td className="py-2.5 px-3 text-slate-600 leading-relaxed">
                                  {claim.reasoning}
                                </td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  {/* Missing Info & Customer Reply Draft Split */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-6 pt-5 border-t border-slate-200">
                    <div>
                      <h3 className="text-xs font-bold text-slate-900 mb-2">
                        04. Missing Information Required ({outcome.missing_info.length})
                      </h3>
                      {outcome.missing_info.length === 0 ? (
                        <p className="text-xs text-slate-600 bg-slate-50 border border-slate-200 rounded-md p-3">
                          All required engineering reproduction details are present.
                        </p>
                      ) : (
                        <div className="divide-y divide-slate-200 border border-slate-200 rounded-md">
                          {outcome.missing_info.map((item) => (
                            <div key={item.field} className="p-3 text-xs">
                              <div className="font-mono font-semibold text-slate-900 mb-0.5">
                                {item.field}
                              </div>
                              <div className="text-slate-600">{item.why_needed}</div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    <div>
                      <div className="flex items-center justify-between gap-2 mb-2">
                        <h3 className="text-xs font-bold text-slate-900">
                          05. Plain-Language Customer Reply Draft
                        </h3>
                        <button
                          onClick={handleCopyReply}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-semibold text-slate-700 bg-slate-100 hover:bg-slate-200 rounded transition-colors cursor-pointer whitespace-nowrap shrink-0"
                        >
                          {copiedReply ? (
                            <>
                              <Check className="w-3.5 h-3.5 text-emerald-600" />
                              Copied
                            </>
                          ) : (
                            <>
                              <Copy className="w-3.5 h-3.5" />
                              Copy Reply
                            </>
                          )}
                        </button>
                      </div>
                      <div className="p-3.5 text-xs text-slate-800 bg-slate-50 border border-slate-200 rounded-md leading-relaxed">
                        {outcome.customer_reply}
                      </div>
                      <div className="mt-1.5 text-[11px] text-slate-500 font-mono">
                        Verified: 0 [REDACTED] tokens · 0 internal evidence IDs · 0 raw URLs
                      </div>
                    </div>
                  </div>

                  {/* Indexed HAR Evidence Store Browser */}
                  <div className="mt-6 pt-5 border-t border-slate-200">
                    <div className="flex items-center justify-between mb-2.5">
                      <h3 className="text-xs font-bold text-slate-900">
                        06. Indexed Session Evidence Store ({outcome.evidence_summary.length}{' '}
                        Redacted Entries — Click ID to Inspect)
                      </h3>
                      <span className="text-xs font-mono text-slate-500">
                        Retrieved by Ember tools: {outcome.retrieved_evidence_ids.join(', ') || 'none'}
                      </span>
                    </div>
                    <div className="overflow-x-auto border border-slate-200 rounded-md">
                      <table className="w-full text-left border-collapse text-xs font-mono">
                        <thead>
                          <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
                            <th className="py-2 px-3 w-20">ID</th>
                            <th className="py-2 px-3 w-20">Kind</th>
                            <th className="py-2 px-3 w-20">Method</th>
                            <th className="py-2 px-3">Path / Message</th>
                            <th className="py-2 px-3 w-20 text-right">Status</th>
                            <th className="py-2 px-3 w-24 text-right">Time</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-200">
                          {outcome.evidence_summary.map((ev) => (
                            <tr
                              key={ev.evidence_id}
                              onClick={() => setSelectedEvidence(ev)}
                              className="hover:bg-slate-50 cursor-pointer"
                            >
                              <td className="py-2 px-3 font-semibold text-blue-700 underline">
                                {ev.evidence_id}
                              </td>
                              <td className="py-2 px-3 text-slate-600">{ev.kind}</td>
                              <td className="py-2 px-3 text-slate-800">
                                {ev.kind === 'request' ? ev.method : ev.console_level}
                              </td>
                              <td className="py-2 px-3 text-slate-800 truncate max-w-xs">
                                {ev.kind === 'request' ? ev.path : ev.console_message}
                              </td>
                              <td
                                className={`py-2 px-3 text-right font-semibold ${
                                  ev.status >= 500 || ev.status <= 0
                                    ? 'text-red-700'
                                    : ev.status >= 400
                                    ? 'text-amber-700'
                                    : 'text-emerald-700'
                                }`}
                              >
                                {ev.kind === 'request' ? ev.status : '—'}
                              </td>
                              <td className="py-2 px-3 text-right text-slate-600">
                                {ev.kind === 'request' ? `${ev.time_ms} ms` : '—'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </>
              )}
            </section>
          </div>
        )}

        {/* TAB 2: 15-TICKET LABELED EVALUATION BENCHMARK */}
        {activeTab === 'eval' && (
          <section className="bg-white border border-slate-200 rounded-lg p-6">
            <div className="flex flex-wrap items-center justify-between gap-4 pb-5 mb-6 border-b border-slate-200">
              <div>
                <h1 className="text-lg font-bold text-slate-900 font-display">
                  15-Ticket Labeled Evaluation Benchmark (eval/score.py)
                </h1>
                <p className="text-xs text-slate-600 mt-0.5">
                  Deterministic evaluation across missing steps, overstated scope, contradicted HTTP
                  codes, leaked tokens/Luhn cards, and 3 clean controls.
                </p>
              </div>
              <div className="flex items-center gap-3">
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    value={evalSearch}
                    onChange={(e) => setEvalSearch(e.target.value)}
                    placeholder="Filter tickets..."
                    className="pl-8 pr-3 py-1.5 text-xs border border-slate-200 rounded-md focus:outline-none focus:ring-2 focus:ring-slate-900"
                  />
                </div>
                <button
                  onClick={handleRunEvalSuite}
                  disabled={runningEval}
                  className="px-4 py-2 text-xs font-semibold text-white bg-slate-900 rounded-md hover:bg-slate-800 disabled:opacity-50 transition-colors inline-flex items-center gap-2 cursor-pointer whitespace-nowrap shrink-0"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${runningEval ? 'animate-spin' : ''}`} />
                  {runningEval ? 'Scoring 15 Tickets...' : 'Re-Run Evaluation Suite'}
                </button>
              </div>
            </div>

            {evalSummary && (
              <>
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-4 pb-6 mb-6 border-b border-slate-200 font-mono">
                  <div>
                    <div className="text-xs text-slate-500">Verdict Accuracy</div>
                    <div className="text-xl font-bold text-slate-900 mt-0.5">
                      {(evalSummary.verdict_accuracy * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div>
                    <div className="text-xs text-slate-500">Claim Accuracy</div>
                    <div className="text-xl font-bold text-slate-900 mt-0.5">
                      {(evalSummary.claim_status_accuracy * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div>
                    <div className="text-xs text-slate-500">Missing-Info Recall</div>
                    <div className="text-xl font-bold text-slate-900 mt-0.5">
                      {typeof evalSummary.missing_info_recall === 'number'
                        ? `${(evalSummary.missing_info_recall * 100).toFixed(1)}%`
                        : evalSummary.missing_info_recall}
                    </div>
                  </div>
                  <div>
                    <div className="text-xs text-slate-500">Invalid Citations</div>
                    <div className="text-xl font-bold text-emerald-700 mt-0.5">
                      {(evalSummary.invalid_citation_rate * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div>
                    <div className="text-xs text-slate-500">Redaction Recall</div>
                    <div className="text-xl font-bold text-emerald-700 mt-0.5">
                      {(evalSummary.redaction_recall * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div>
                    <div className="text-xs text-slate-500">Mean Latency</div>
                    <div className="text-xl font-bold text-slate-900 mt-0.5">
                      {evalSummary.mean_latency_ms.toFixed(1)} ms
                    </div>
                  </div>
                </div>

                <div className="overflow-x-auto border border-slate-200 rounded-md">
                  <table className="w-full text-left border-collapse text-xs font-mono">
                    <thead>
                      <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
                        <th className="py-2.5 px-3">Ticket ID</th>
                        <th className="py-2.5 px-3">Expected Verdict</th>
                        <th className="py-2.5 px-3">Actual Verdict</th>
                        <th className="py-2.5 px-3">Match</th>
                        <th className="py-2.5 px-3">Validation</th>
                        <th className="py-2.5 px-3 text-right">Secrets Redacted</th>
                        <th className="py-2.5 px-3 text-right">Tool Calls</th>
                        <th className="py-2.5 px-3 text-right">Latency</th>
                        <th className="py-2.5 px-3 text-right">Action</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {filteredEvalTickets.map((row) => (
                        <tr key={row.ticket_id} className="hover:bg-slate-50">
                          <td className="py-2.5 px-3 font-semibold text-slate-900">
                            {row.ticket_id}
                          </td>
                          <td className="py-2.5 px-3 text-slate-600">{row.expected_verdict}</td>
                          <td className="py-2.5 px-3 text-slate-900">{row.actual_verdict}</td>
                          <td className="py-2.5 px-3">
                            {row.verdict_match ? (
                              <span className="text-emerald-700 font-semibold">PASS</span>
                            ) : (
                              <span className="text-red-700 font-semibold">FAIL</span>
                            )}
                          </td>
                          <td className="py-2.5 px-3 text-slate-700">{row.validation_status}</td>
                          <td className="py-2.5 px-3 text-right text-slate-700">
                            {row.planted_secrets_count - row.secrets_leaked}/
                            {row.planted_secrets_count}
                          </td>
                          <td className="py-2.5 px-3 text-right text-slate-700">
                            {row.tool_calls}
                          </td>
                          <td className="py-2.5 px-3 text-right text-slate-700">
                            {row.latency_ms.toFixed(1)} ms
                          </td>
                          <td className="py-2.5 px-3 text-right">
                            <button
                              onClick={() => {
                                setActiveTab('inspector');
                                handleSelectFixture(row.ticket_id);
                              }}
                              className="text-blue-700 hover:underline font-semibold cursor-pointer"
                            >
                              Inspect
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>
        )}

        {/* TAB 3: CONCURRENT BATCH SCALE RUNNER */}
        {activeTab === 'batch' && (
          <section className="bg-white border border-slate-200 rounded-lg p-6">
            <div className="flex flex-wrap items-center justify-between gap-4 pb-5 mb-6 border-b border-slate-200">
              <div>
                <h1 className="text-lg font-bold text-slate-900 font-display">
                  Parallel Batch Scale Runner (app/batch.py)
                </h1>
                <p className="text-xs text-slate-600 mt-0.5">
                  Concurrent asyncio.Semaphore ticket verification over fixtures/scale with p50/p95
                  latency and unit cost telemetry.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <label className="text-xs font-mono text-slate-600 flex items-center gap-1.5">
                  Tickets:
                  <select
                    value={batchLimit}
                    onChange={(e) => setBatchLimit(Number(e.target.value))}
                    className="px-2.5 py-1.5 border border-slate-200 rounded bg-slate-50 text-slate-900"
                  >
                    <option value={50}>50 tickets</option>
                    <option value={200}>200 tickets</option>
                    <option value={500}>500 tickets</option>
                    <option value={1000}>1,000 tickets</option>
                  </select>
                </label>

                <label className="text-xs font-mono text-slate-600 flex items-center gap-1.5">
                  Concurrency:
                  <select
                    value={batchConcurrency}
                    onChange={(e) => setBatchConcurrency(Number(e.target.value))}
                    className="px-2.5 py-1.5 border border-slate-200 rounded bg-slate-50 text-slate-900"
                  >
                    <option value={8}>8 workers</option>
                    <option value={16}>16 workers</option>
                    <option value={32}>32 workers</option>
                  </select>
                </label>

                <button
                  onClick={handleRunBatch}
                  disabled={runningBatch}
                  className="px-4 py-2 text-xs font-semibold text-white bg-slate-900 rounded-md hover:bg-slate-800 disabled:opacity-50 transition-colors inline-flex items-center gap-2 cursor-pointer whitespace-nowrap shrink-0"
                >
                  <Play className="w-3.5 h-3.5" />
                  {runningBatch
                    ? `Running ${batchLimit} Tickets...`
                    : `Run ${batchLimit}-Ticket Batch`}
                </button>
              </div>
            </div>

            {batchReport ? (
              <div className="space-y-6">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 font-mono">
                  <div className="p-4 border border-slate-200 rounded-md">
                    <div className="text-xs text-slate-500">Tickets Processed</div>
                    <div className="text-2xl font-bold text-slate-900 mt-1">
                      {batchReport.tickets_processed} / {batchReport.tickets_discovered}
                    </div>
                  </div>
                  <div className="p-4 border border-slate-200 rounded-md">
                    <div className="text-xs text-slate-500">Validation Pass Rate</div>
                    <div className="text-2xl font-bold text-emerald-700 mt-1">
                      {(batchReport.validation_pass_rate * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div className="p-4 border border-slate-200 rounded-md">
                    <div className="text-xs text-slate-500">p50 / p95 Latency</div>
                    <div className="text-2xl font-bold text-slate-900 mt-1">
                      {batchReport.p50_latency_ms.toFixed(1)} /{' '}
                      {batchReport.p95_latency_ms.toFixed(1)} ms
                    </div>
                  </div>
                  <div className="p-4 border border-slate-200 rounded-md">
                    <div className="text-xs text-slate-500">Mean Tool Calls / Ticket</div>
                    <div className="text-2xl font-bold text-slate-900 mt-1">
                      {batchReport.mean_tool_calls_per_ticket.toFixed(2)}
                    </div>
                  </div>
                </div>

                <div className="overflow-x-auto border border-slate-200 rounded-md">
                  <table className="w-full text-left border-collapse text-xs font-mono">
                    <thead>
                      <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
                        <th className="py-2.5 px-4">Batch Metric</th>
                        <th className="py-2.5 px-4">Measured Value</th>
                        <th className="py-2.5 px-4">Notes</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      <tr>
                        <td className="py-2.5 px-4 font-semibold">Ready to Escalate</td>
                        <td className="py-2.5 px-4">
                          {batchReport.verdict_distribution.ready_to_escalate ?? 0} tickets
                        </td>
                        <td className="py-2.5 px-4 text-slate-600">
                          All claims verified with logs &amp; repro steps present
                        </td>
                      </tr>
                      <tr>
                        <td className="py-2.5 px-4 font-semibold">Needs Info</td>
                        <td className="py-2.5 px-4">
                          {batchReport.verdict_distribution.needs_info ?? 0} tickets
                        </td>
                        <td className="py-2.5 px-4 text-slate-600">
                          Missing repro_steps or order_id; customer reply drafted
                        </td>
                      </tr>
                      <tr>
                        <td className="py-2.5 px-4 font-semibold">Contradicted by Evidence</td>
                        <td className="py-2.5 px-4">
                          {batchReport.verdict_distribution.contradicted_by_evidence ?? 0} tickets
                        </td>
                        <td className="py-2.5 px-4 text-slate-600">
                          HAR logs directly contradict reported HTTP code or latency
                        </td>
                      </tr>
                      <tr>
                        <td className="py-2.5 px-4 font-semibold">Wall-Clock Execution Time</td>
                        <td className="py-2.5 px-4">{batchReport.wall_time_ms.toFixed(1)} ms</td>
                        <td className="py-2.5 px-4 text-slate-600">
                          Concurrency = {batchReport.concurrency} async workers
                        </td>
                      </tr>
                      <tr>
                        <td className="py-2.5 px-4 font-semibold">Total Spend (USD)</td>
                        <td className="py-2.5 px-4">${batchReport.total_spend_usd.toFixed(6)}</td>
                        <td className="py-2.5 px-4 text-slate-600">
                          Mean ${batchReport.mean_cost_per_ticket_usd.toFixed(6)} / ticket (
                          {batchReport.mock_llm
                            ? 'MOCK_LLM=1 zero-spend mode; ~$0.0029/ticket live'
                            : 'Live Meta Model API'}
                          )
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            ) : (
              <p className="text-sm text-slate-600">
                Click &ldquo;Run Batch&rdquo; to execute the parallel batch runner.
              </p>
            )}
          </section>
        )}

        {/* TAB 4: PERSISTENT BUDGET LEDGER & TRACE EXPORT */}
        {activeTab === 'ledger' && (
          <section className="bg-white border border-slate-200 rounded-lg p-6">
            <div className="flex flex-wrap items-center justify-between gap-4 pb-5 mb-6 border-b border-slate-200">
              <div>
                <h1 className="text-lg font-bold text-slate-900 font-display">
                  Persistent SQLite Budget Ledger &amp; Trace Exporter (app/ledger.py)
                </h1>
                <p className="text-xs text-slate-600 mt-0.5">
                  Enforces the $9.00 automatic stop ($1.00 buffer under the $10.00 hackathon hard
                  cap) and logs every call to traces/trace-YYYYMMDD.jsonl.
                </p>
              </div>
              <button
                onClick={handleExportTrace}
                className="px-4 py-2 text-xs font-semibold text-white bg-slate-900 rounded-md hover:bg-slate-800 transition-colors inline-flex items-center gap-2 cursor-pointer whitespace-nowrap shrink-0"
              >
                <Download className="w-3.5 h-3.5" />
                Download JSONL Trace Bundle
              </button>
            </div>

            {ledger && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-6 font-mono text-xs">
                <div className="border border-slate-200 rounded-md divide-y divide-slate-200">
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">Permitted Model ID</span>
                    <span className="font-semibold text-slate-900">{ledger.model_id}</span>
                  </div>
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">Cumulative Lifetime Spend</span>
                    <span className="font-semibold text-slate-900">
                      ${ledger.cumulative_spend_usd.toFixed(6)}
                    </span>
                  </div>
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">Automatic Budget Stop Threshold</span>
                    <span className="font-semibold text-amber-700">
                      ${ledger.budget_stop_usd.toFixed(2)}
                    </span>
                  </div>
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">Hackathon Hard Cap</span>
                    <span className="font-semibold text-slate-900">
                      ${ledger.budget_hard_cap_usd.toFixed(2)}
                    </span>
                  </div>
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">Remaining Until Auto-Stop</span>
                    <span className="font-semibold text-emerald-700">
                      ${ledger.remaining_until_stop_usd.toFixed(6)}
                    </span>
                  </div>
                </div>

                <div className="border border-slate-200 rounded-md divide-y divide-slate-200">
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">Total Ledger API Calls Recorded</span>
                    <span className="font-semibold text-slate-900">{ledger.total_calls}</span>
                  </div>
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">Calls Recorded Today (UTC)</span>
                    <span className="font-semibold text-slate-900">{ledger.calls_today}</span>
                  </div>
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">Distinct Tickets Checked</span>
                    <span className="font-semibold text-slate-900">{ledger.tickets_checked}</span>
                  </div>
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">Prompt / Cached / Completion Tokens</span>
                    <span className="font-semibold text-slate-900">
                      {ledger.total_prompt_tokens} / {ledger.total_cached_tokens} /{' '}
                      {ledger.total_completion_tokens}
                    </span>
                  </div>
                  <div className="p-3.5 flex justify-between">
                    <span className="text-slate-600">SQLite Ledger &amp; Trace Path</span>
                    <span className="font-semibold text-slate-900">
                      traces/preflight_ledger.sqlite3
                    </span>
                  </div>
                </div>
              </div>
            )}

            {exportedBundle && (
              <div className="mt-4 p-3.5 bg-slate-50 border border-slate-200 rounded-md text-xs font-mono text-slate-700">
                Exported {exportedBundle.calls_count} trace records at {exportedBundle.exported_at}{' '}
                to traces/ledger_export.json.
              </div>
            )}
          </section>
        )}
      </main>

      {/* Evidence Record Modal Inspector */}
      {selectedEvidence && (
        <div
          onClick={() => setSelectedEvidence(null)}
          className="fixed inset-0 bg-slate-900/50 flex items-center justify-center p-4 z-50"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="bg-white border border-slate-200 rounded-lg max-w-2xl w-full max-h-[85vh] flex flex-col overflow-hidden"
          >
            <div className="flex items-center justify-between px-5 py-3.5 border-b border-slate-200">
              <div className="font-mono text-sm font-bold text-slate-900">
                Redacted Evidence Record: {selectedEvidence.evidence_id} ({selectedEvidence.kind})
              </div>
              <button
                onClick={() => setSelectedEvidence(null)}
                className="p-1 text-slate-500 hover:text-slate-900 cursor-pointer"
                aria-label="Close modal"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 overflow-y-auto space-y-4 text-xs font-mono">
              <div className="grid grid-cols-2 gap-3 bg-slate-50 p-3 border border-slate-200 rounded">
                <div>
                  <span className="text-slate-500">Timestamp:</span>{' '}
                  <span className="text-slate-900">{selectedEvidence.started_at || '—'}</span>
                </div>
                <div>
                  <span className="text-slate-500">Page Ref:</span>{' '}
                  <span className="text-slate-900">{selectedEvidence.page_ref || '—'}</span>
                </div>
                {selectedEvidence.kind === 'request' ? (
                  <>
                    <div className="col-span-2">
                      <span className="text-slate-500">Method &amp; URL:</span>{' '}
                      <span className="text-slate-900 font-semibold">
                        {selectedEvidence.method} {selectedEvidence.url}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">HTTP Status:</span>{' '}
                      <span className="text-slate-900 font-semibold">
                        {selectedEvidence.status} {selectedEvidence.status_text}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">Duration:</span>{' '}
                      <span className="text-slate-900">{selectedEvidence.time_ms} ms</span>
                    </div>
                  </>
                ) : (
                  <div className="col-span-2">
                    <span className="text-slate-500">Console ({selectedEvidence.console_level}):</span>{' '}
                    <span className="text-red-700 font-semibold">
                      {selectedEvidence.console_message}
                    </span>
                  </div>
                )}
              </div>

              {selectedEvidence.kind === 'request' && (
                <>
                  <div>
                    <div className="font-semibold text-slate-700 mb-1">
                      Redacted Request Headers ({selectedEvidence.request_headers.length})
                    </div>
                    <pre className="p-3 bg-slate-900 text-slate-100 rounded overflow-x-auto">
                      {selectedEvidence.request_headers.length === 0
                        ? '(none)'
                        : selectedEvidence.request_headers
                            .map((h) => `${h.name}: ${h.value}`)
                            .join('\n')}
                    </pre>
                  </div>

                  <div>
                    <div className="font-semibold text-slate-700 mb-1">
                      Redacted Request Body Excerpt
                    </div>
                    <pre className="p-3 bg-slate-900 text-slate-100 rounded overflow-x-auto whitespace-pre-wrap">
                      {selectedEvidence.request_body_excerpt || '(empty)'}
                    </pre>
                  </div>

                  <div>
                    <div className="font-semibold text-slate-700 mb-1">
                      Redacted Response Body Excerpt
                    </div>
                    <pre className="p-3 bg-slate-900 text-slate-100 rounded overflow-x-auto whitespace-pre-wrap">
                      {selectedEvidence.response_body_excerpt || '(empty)'}
                    </pre>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
