import {list, obj, str, type Row} from '../../lib/data';
import Value from './Value';

export default function StoredAISummary({summary, runId}: {summary?: Row; runId: string}) {
  if (!summary || Object.keys(summary).length === 0) return null;
  if (summary.status !== 'ready') {
    return <p className="muted">AI explanation unavailable. {str(summary.reason)} The recorded summary follows.</p>;
  }
  const usage = obj(summary.usage);
  return <section className="card" data-ai-summary>
    <h2>AI-selected evidence summary</h2>
    <p className="muted">The model selected and organised recorded statements. Numbers and wording are validated against stored facts.</p>
    {['outcome', 'changes', 'limitations'].map(section => <div key={section}>
      <h3>{section === 'outcome' ? 'Outcome' : section === 'changes' ? 'Measured changes' : 'Scope and limitations'}</h3>
      {list(obj(summary.sections)[section]).map(fact => <p key={str(fact.fact_id)}>
        <Value label={`AI summary evidence ${str(fact.fact_id)}`} runId={runId} value={fact}
          references={Array.isArray(fact.evidence) ? fact.evidence as string[] : []}
          why="The AI selected this statement from the backend's recorded facts.">
          {str(fact.text)} Evidence
        </Value>
      </p>)}
    </div>)}
    <p className="muted">Generated with <Value label="Summary provenance" value={summary} runId={runId}>{str(summary.model)}</Value>. Generation usage <Value label="Summary generation usage" value={usage} runId={runId}>{String(usage.network_attempts)} network attempts and {String(usage.charged_tokens)} tokens</Value>. Viewing uses the saved artifact.</p>
  </section>;
}
