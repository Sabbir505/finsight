import { PageHeader, Section } from "../components/UI";

// Measured with scripts/evaluate_accuracy.py against subq-savant-1.4.
// Open-book = raw filing pages only. Oracle = a metric digest containing the
// answer, i.e. an upper bound, not real accuracy.
const OPEN_BOOK = [
  { budget: "20k", within: 33.3, exact: 26.7, ci: "19–51%", correct: 10, n: 30 },
  { budget: "100k", within: 60.0, exact: 53.3, ci: "42–75%", correct: 18, n: 30 },
  { budget: "400k", within: 83.3, exact: 70.0, ci: "66–92%", correct: 25, n: 30 },
];

const BENCHMARKS = [
  { system: "GPT-4-Turbo, full filing in context", test: "FinanceBench (150 cases)", result: "79%", status: "PUBLISHED" },
  { system: "GPT-4-Turbo, single vector store (RAG)", test: "FinanceBench (150 cases)", result: "50%", status: "PUBLISHED" },
  { system: "GPT-4-Turbo, oracle evidence pages", test: "FinanceBench (150 cases)", result: "85%", status: "PUBLISHED" },
  { system: "Best FinQA model (2021)", test: "FinQA test set", result: "61.24%", status: "PUBLISHED" },
  { system: "Human finance experts", test: "FinQA test set", result: "91.16%", status: "PUBLISHED" },
  { system: "17 LLMs averaged (Fin-RATE)", test: "longitudinal vs single-doc", result: "−18.6 pp", status: "PUBLISHED" },
  { system: "17 LLMs averaged (Fin-RATE)", test: "cross-entity vs single-doc", result: "−14.35 pp", status: "PUBLISHED" },
  { system: "BloombergGPT (50B)", test: "ConvFinQA dev", result: "43.41% exact", status: "PUBLISHED" },
  { system: "AlphaSense (vendor claim)", test: "citation accuracy", result: "98%", status: "PUBLISHED" },
  { system: "FinChat / Fiscal.ai (vendor claim)", test: "FinanceBench comparison", result: "2–4× vs general LLMs", status: "PUBLISHED" },
  { system: "Koyfin", test: "AI accuracy", result: "no numeric claim", status: "PUBLISHED" },
  { system: "FinSight · subq-savant-1.4", test: "oracle digest (upper bound)", result: "100% (10 q)", status: "MEASURED" },
  { system: "FinSight · subq-savant-1.4", test: "open-book, 20k pages", result: "33.3%", status: "MEASURED" },
  { system: "FinSight · subq-savant-1.4", test: "open-book, 100k pages", result: "60.0%", status: "MEASURED" },
  { system: "FinSight · subq-savant-1.4", test: "open-book, 400k pages", result: "83.3%", status: "MEASURED" },
  { system: "FinSight deterministic layer", test: "data consistency (no model)", result: "69/69", status: "MEASURED" },
];

function Bar({ value }: { value: number }) {
  return (
    <span className="inline-flex items-center gap-2">
      <span className="h-1 w-24 overflow-hidden rounded-sm bg-panel2">
        <span className="block h-full bg-brass" style={{ width: `${value}%` }} />
      </span>
      <span className="num w-12 text-right">{value.toFixed(1)}%</span>
    </span>
  );
}

export function Evaluation() {
  return (
    <div>
      <PageHeader
        title="Evaluation"
        sub="How accurately FinSight answers with subq-savant-1.4 - measured, including where it fails."
      />

      <Section title="Headline" aside="open-book, 30 XBRL-derived questions">
        <div className="max-w-3xl text-[13px] leading-6 text-muted">
          <p>
            Open-book accuracy rises from <span className="num text-ink">33.3%</span> at a 20k-token
            page budget to <span className="num text-ink">60.0%</span> at 100k and
            <span className="num text-ink"> 83.3%</span> at 400k. The model reasons correctly when
            the evidence is in context; finding the right evidence is what improves with context.
          </p>
          <p className="mt-2">
            The earlier figure of ~98% came from an <span className="text-down">oracle</span> setup
            that put the exact figures in the prompt. It is reported here as an upper bound only -
            it is not the product's accuracy.
          </p>
        </div>
      </Section>

      <Section title="Open-book accuracy vs context budget" aside="raw filing pages only · 95% Wilson CI">
        <table className="w-full max-w-3xl border-collapse text-[13px]">
          <thead>
            <tr className="text-left text-xs text-faint">
              <th className="py-2 pr-4 font-normal">Budget</th>
              <th className="py-2 pr-4 font-normal">Within 1%</th>
              <th className="py-2 pr-4 font-normal">95% CI</th>
              <th className="py-2 pr-4 font-normal">Exact</th>
              <th className="py-2 font-normal">Correct</th>
            </tr>
          </thead>
          <tbody>
            {OPEN_BOOK.map((row) => (
              <tr key={row.budget} className="border-t border-line/70">
                <td className="num py-2 pr-4 text-ink">{row.budget} tokens</td>
                <td className="py-2 pr-4"><Bar value={row.within} /></td>
                <td className="num py-2 pr-4 text-muted">{row.ci}</td>
                <td className="num py-2 pr-4 text-muted">{row.exact.toFixed(1)}%</td>
                <td className="num py-2 text-muted">{row.correct}/{row.n}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-3 max-w-3xl text-xs leading-5 text-faint">
          2.5× accuracy from a 20× larger context - monotonic across all three points on the same
          question set. No point reaches 100%: 5 of 30 answers were still wrong or abstained at 400k.
        </p>
      </Section>

      <Section title="Oracle vs open-book" aside="same 10 questions">
        <div className="max-w-3xl space-y-1 text-[13px]">
          <div className="flex justify-between border-b border-line/60 py-1.5">
            <span className="text-muted">Oracle digest (answer in the prompt)</span>
            <span className="num text-ink">10/10 = 100%</span>
          </div>
          <div className="flex justify-between border-b border-line/60 py-1.5">
            <span className="text-muted">Open-book (raw pages)</span>
            <span className="num text-ink">6/10 = 60%</span>
          </div>
          <div className="flex justify-between py-1.5">
            <span className="text-muted">Gap caused by removing the answer key</span>
            <span className="num text-down">−40 pp</span>
          </div>
        </div>
      </Section>

      <Section title="Deterministic checks" aside="no model involved">
        <ul className="max-w-3xl space-y-1.5 text-[13px] text-muted">
          <li><span className="num text-ink">5/5</span> seeded metric restatements found (recall), <span className="num text-ink">0</span> false positives on a clean company.</li>
          <li><span className="num text-ink">4/4</span> stored management-outcome classes reproduced (only 4 adjudicated statements exist - small sample).</li>
          <li><span className="num text-ink">69/69</span> golden answers re-derived from the database in deterministic mode. This is a consistency check of the data layer, not evidence of model accuracy.</li>
        </ul>
      </Section>

      <Section title="Comparison with published numbers" aside="context, not a single leaderboard">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] border-collapse text-[13px]">
            <thead>
              <tr className="text-left text-xs text-faint">
                <th className="py-2 pr-4 font-normal">System</th>
                <th className="py-2 pr-4 font-normal">Test</th>
                <th className="py-2 pr-4 font-normal">Result</th>
                <th className="py-2 font-normal">Status</th>
              </tr>
            </thead>
            <tbody>
              {BENCHMARKS.map((row, index) => (
                <tr key={index} className="border-t border-line/70">
                  <td className="py-1.5 pr-4 text-ink">{row.system}</td>
                  <td className="py-1.5 pr-4 text-muted">{row.test}</td>
                  <td className="num py-1.5 pr-4 text-muted">{row.result}</td>
                  <td className="py-1.5">
                    <span className={`text-[11px] ${row.status === "MEASURED" ? "text-brass" : "text-faint"}`}>
                      {row.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 max-w-3xl text-xs leading-5 text-faint">
          The benchmark sets differ (filings, question types, grading rules), so this table compares
          context rather than ranking systems. Vendor claims are self-reported and not independently
          reproduced. FinSight's numbers come from a small internal golden set; 50 questions has a
          wide confidence interval, so no row supports "better than X".
        </p>
      </Section>

      <Section title="Method">
        <ul className="max-w-3xl list-disc space-y-1 pl-5 text-[13px] leading-6 text-muted">
          <li>Golden answers come from SEC XBRL facts in the local database - not hand-written.</li>
          <li>Open-book mode supplies only raw filing pages assembled by the same context service the product uses, and asserts no metric digest reaches the prompt.</li>
          <li>Answers are graded by parsing the number (currency symbols, commas, parentheses negatives, million/billion suffixes) and requiring it within 1% of the golden value; exact match is reported separately.</li>
          <li>Cross-company questions use entity-swap traps: 0 attribution errors across all runs.</li>
          <li>Full raw results and the harness live in <span className="num">docs/ACCURACY.md</span> and <span className="num">scripts/evaluate_accuracy.py</span>.</li>
        </ul>
      </Section>
    </div>
  );
}
