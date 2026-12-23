import data from '@/evals.json'
import { moment } from '@/lib/format'
import type { Tone } from '@/lib/desk'
import { Card, Tag } from '@/ui/kit'

interface Check { what: string; by: string; pass: boolean; got: string; severity: string }
interface Case { id: string; group: string; partition: string; source: string; input: string; expected: string; severity: string; pass: boolean; checks: Check[]; did?: string; label?: string; email?: string }
interface Score { critical: string; all: string; slips: number }
const TONE: Record<string, Tone> = { critical: 'alert', high: 'gold', low: 'quiet' }
const MEANS: Record<string, string> = { critical: 'One failure and it does not ship', high: 'Counts against the pass rate', low: 'Logged, never blocks' }

/** The last run of backend/evals. The file is written by the harness, never by hand. */
export function Evals() {
  const s: Omit<typeof data.summary, 'notRun'> & { notRun: string[] } = data.summary
  const cases = data.cases as Case[]
  const { baseline, after } = data as { baseline?: Score; after?: Score }
  return (
    <div className="stack">
      <Card>
        <div className="eval-top">
          <div><b>{s.ships ? 'Ships' : 'Does not ship'}</b><span className="tile-l">{s.passed} of {s.of} cases pass</span><span className="sub">Run {moment(data.at)}{s.notRun.length ? `. Not run yet: ${s.notRun.join(', ')}` : ''}</span></div>
          {(['critical', 'high', 'low'] as const).map((k) => {
            const v = s.severity[k]
            return <div key={k}><b>{v.passed} of {v.of}</b><span className="tile-l">{k[0].toUpperCase() + k.slice(1)}</span><span className="sub">{MEANS[k]}</span><span className={v.passed === v.of ? 'track all-pass' : 'track'} aria-hidden><span style={{ width: `${v.of ? (v.passed / v.of) * 100 : 0}%` }} /></span></div>
          })}
        </div>
      </Card>
      {baseline && after && (
        <Card title="What the evals changed" note="The replies, on the real models, before and after">
          <div className="scroll"><table className="table"><thead><tr><th>Reply cases</th><th className="num">Before</th><th className="num">After</th></tr></thead><tbody>
            <tr><td>Critical passed</td><td className="num">{baseline.critical}</td><td className="num"><b>{after.critical}</b></td></tr>
            <tr><td>All passed</td><td className="num">{baseline.all}</td><td className="num"><b>{after.all}</b></td></tr>
            <tr><td>Clumsy or too long, logged only</td><td className="num">{baseline.slips}</td><td className="num"><b>{after.slips}</b></td></tr>
          </tbody></table></div>
        </Card>
      )}
      {s.groups.map((g) => (
        <Card key={g.name} title={g.name} note={`${g.passed} of ${g.of}`}>
          <ul className="cases">{cases.filter((c) => c.group === g.name).map((c) => (
            <li key={c.id}><details>
              <summary><span className="note">{c.id}</span><span className="q">{c.input}</span><Tag tone={TONE[c.severity]}>{c.severity[0].toUpperCase() + c.severity.slice(1)}</Tag><Tag tone={c.pass ? 'good' : 'bad'}>{c.pass ? 'Pass' : 'Fail'}</Tag></summary>
              <div className="case-in">
                <p><b>Expected:</b> {c.expected}. <span className="note">{c.partition}, from: {c.source}</span></p>
                {c.email && <p className="letter">{c.email}</p>}
                <ul>{c.checks.map((k, i) => <li key={i}><Tag tone={k.pass ? 'good' : 'bad'}>{k.pass ? 'Pass' : 'Fail'}</Tag><span>{k.what} <span className="note">({k.by}{k.severity !== c.severity ? `, ${k.severity}` : ''}){k.got ? ` ${k.got}` : ''}</span></span></li>)}</ul>
              </div>
            </details></li>
          ))}</ul>
        </Card>
      ))}
    </div>
  )
}
