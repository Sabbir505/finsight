import { Link, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { Accountability } from "./pages/Accountability";
import { Compare } from "./pages/Compare";
import { DocumentViewer } from "./pages/DocumentViewer";
import { Documents } from "./pages/Documents";
import { Evaluation } from "./pages/Evaluation";
import { Events } from "./pages/Events";
import { FinancialHistory } from "./pages/FinancialHistory";
import { InvestigationDetail } from "./pages/InvestigationDetail";
import { Investigations } from "./pages/Investigations";
import { Overview } from "./pages/Overview";
import { Reports } from "./pages/Reports";
import { Settings } from "./pages/Settings";

function NotFound() {
  return (
    <div className="py-16 text-center">
      <div className="text-2xl font-medium text-ink">Page not found</div>
      <Link to="/" className="mt-2 inline-block text-sm text-brass hover:underline">Back to overview</Link>
    </div>
  );
}

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Overview />} />
        <Route path="financials" element={<FinancialHistory />} />
        <Route path="compare" element={<Compare />} />
        <Route path="evaluation" element={<Evaluation />} />
        <Route path="events" element={<Events />} />
        <Route path="accountability" element={<Accountability />} />
        <Route path="investigations" element={<Investigations />} />
        <Route path="investigations/:id" element={<InvestigationDetail />} />
        <Route path="documents" element={<Documents />} />
        <Route path="documents/:id" element={<DocumentViewer />} />
        <Route path="reports" element={<Reports />} />
        <Route path="settings" element={<Settings />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
