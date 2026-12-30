import { useEffect, useRef, useState } from 'react';
import { api, ApiError, download, send } from '../api';
import type { Note, Place, SliceNode } from '../types';
import type { Provider } from './AiSettings';
import { Icon } from './Icon';
import { confirmAction } from './Overlays';

const modes = {
  flow: '原理与数据流', engineering: '工程深水区', why: '反事实推演', blank: '关键行重填', trace: '数据流手推',
};
const changes = { delete: '删除这条语句', swap: '与下一条语句换序', volatile: '去掉相关 volatile', clear: '改变清标志时机' };
const verdicts = { correct: '逻辑正确', partial: '部分正确', incorrect: '需要修正' };
type Mode = keyof typeof modes;
type Change = keyof typeof changes;
type Ref = Pick<Place, 'file' | 'line'>;
type Spec = { function: string; depth: number; expand: string[]; collapsed: string[] };
type Explanation = { sections: { title: string; detail: string; refs: Ref[] }[] };
type Blanks = { blanks: { at: Ref; hint: string }[] };
type Trace = { scenario: string; checkpoints: { at: Ref; variable: string }[] };
type Response = { id: string; cached: boolean; result: Explanation | Blanks | Trace };
type Grade = { cached: boolean; reviews: { at: Ref; verdict: keyof typeof verdicts; feedback: string }[]; solutions: string[] };
interface Props {
  pid: string;
  provider?: Provider;
  configure?: () => void;
  spec: Spec | null;
  steps: SliceNode[];
  cursor: Ref | null;
  go: (place: Place) => void;
  onDepth?: (depth: number) => void;
  onMask: (locations: Ref[]) => void;
  onNotes: (notes: Note[]) => void;
}
const location = (ref: Ref) => `${ref.file}:${ref.line}`;

export function Learning(props: Props) {
  const { pid, provider, configure, spec, steps } = props;
  return <section className="learning">
    <header>
      <h2>切片精读</h2>
      <span className="grow" />
      <button type="button" className="text-button" onClick={() => download(api.reportUrl(pid))} title="导出项目笔记、手册锚点和审计发现">导出 Markdown 报告</button>
    </header>
    {!provider?.ready && <div className="lesson-intro">
      <h3>离线读码可正常使用</h3>
      <p>{provider?.error || '配置模型后，可以沿当前切片追踪数据流、推演语句改动，也可以先手推再核对结果。'}</p>
      <div className="lesson-preview-modes" aria-label="支持的精读模式">
        {(Object.keys(modes) as Mode[]).map((id) => (
          <div key={id} className="lesson-preview-item">
            <strong>{modes[id]}</strong>
            <span className="sub">{{
              flow: '追踪输入到输出的每一步数据流转',
              engineering: '核对中断时序、临界区与寄存器副作用',
              why: '推演删改、换序或去掉 volatile 的故障',
              blank: '遮住关键行手写补全并核对反馈',
              trace: '给定初值手推变量变化再对照解析',
            }[id]}</span>
          </div>
        ))}
      </div>
      {configure ? <><p>在 AI 设置中填写兼容端点、模型名和密钥，或启用本机 Ollama。也可在服务端 .env 中配置。</p>
        <button className="button primary" onClick={configure}>打开 AI 设置</button></>
        : <p>请在服务所在电脑的本机地址配置模型。</p>}
    </div>}
    {!spec && <p className="lesson-hint">在左侧“执行主干”选择一个入口，或在“上下文”中从当前函数生成切片。</p>}
    {spec && provider?.ready && <Lesson {...props} spec={spec} provider={provider} key={JSON.stringify([spec, provider])} />}
    {!!steps.length && <details className="lesson-outline">
      <summary>当前切片 · {steps.length} 步</summary>
      {steps.map((step, index) => <button type="button" key={step.key} onClick={() => props.go({ file: step.file!, line: step.start })}>
        <span className="muted">{index + 1}</span><span className="mono clip">{step.name}</span>
        {step.inferred && <span className="tag inferred">推断</span>}
        <span className="sub clip">{step.file}:{step.start}–{step.end}</span>
      </button>)}
    </details>}
  </section>;
}

function Lesson({ pid, spec, provider, cursor, steps, onDepth, onMask, go, onNotes }: Props & { spec: Spec; provider: Provider }) {
  const [mode, setMode] = useState<Mode>('flow');
  const [change, setChange] = useState<Change>('delete');
  const [results, setResults] = useState<Partial<Record<Mode, Response>>>({});
  const [question, setQuestion] = useState('');
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState('');
  const [errorStatus, setErrorStatus] = useState(0);
  const [saved, setSaved] = useState<string[]>([]);
  const [attempts, setAttempts] = useState<Record<string, { answers: string[]; grade?: Grade }>>({});
  const root = steps[0];
  const url = `/api/projects/${pid}/lessons`;
  const response = results[mode];
  const result = response?.result;
  const target = cursor && steps.some((s) => s.file === cursor.file && s.start <= cursor.line && cursor.line <= s.end) ? cursor : null;
  const choice = target ? `${changes[change]} · ${location(target)}` : '';
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const attempt = async (work: () => Promise<void>) => {
    setWaiting(true);
    setError('');
    setErrorStatus(0);
    try { await work(); } catch (reason) {
      if (mounted.current) {
        setError((reason as Error).message);
        setErrorStatus(reason instanceof ApiError ? reason.status : 0);
      }
    }
    finally { if (mounted.current) setWaiting(false); }
  };
  const generate = () => void attempt(async () => {
    const next = await send<Response>('POST', url, { slice: spec, mode, endpoint: provider.base_url,
      ...(mode === 'why' && { target, change }) });
    if (!mounted.current) return;
    if (mode === 'why') setQuestion(choice);
    setResults((old) => ({ ...old, [mode]: next }));
  });
  const save = (id: string, text: string) => void attempt(async () => {
    await api.addNote(pid, { file: root.file!, line: root.start, function: root.qualname,
      text: [`切片精读 · ${modes[mode]}（AI 辅助）`, text].join('\n') });
    const latest = await api.notes(pid);
    if (!mounted.current) return;
    onNotes(latest);
    setSaved((old) => [...old, id]);
  });
  const cite = (ref: Ref, index: number) => <button type="button" key={index} className="link mono" onClick={() => go(ref)}>
    {location(ref)}
  </button>;
  const hasDraft = Object.values(attempts).some((item) => !item.grade && item.answers.some((a) => a.trim().length > 0));
  const changeDepth = async (next: number) => {
    if (!onDepth) return;
    if (hasDraft) {
      const yes = await confirmAction({
        title: '调整切片深度',
        message: '调整切片深度会刷新当前学习内容，未提交的练习作答将会清空。确定继续吗？',
        action: '继续调整',
      });
      if (!yes) return;
    }
    onDepth(next);
  };
  return <>
    <div className="lesson-scope">
      <strong className="mono clip">{root.name}</strong><span>{steps.length} 步</span>
      {steps.some((s) => s.inferred) && <span className="tag inferred">含推断</span>}
      {onDepth && (
        <span className="stepper lesson-depth">
          <span>深度</span>
          <button
            type="button"
            aria-label="减少切片深度"
            disabled={waiting || spec.depth <= 1}
            onClick={() => void changeDepth(spec.depth - 1)}
          >
            <Icon name="minus" size={12} />
          </button>
          <output>{spec.depth}</output>
          <button
            type="button"
            aria-label="增加切片深度"
            disabled={waiting || spec.depth >= 20}
            onClick={() => void changeDepth(spec.depth + 1)}
          >
            <Icon name="plus" size={12} />
          </button>
        </span>
      )}
    </div>
    <p className="lesson-disclosure sub">按需发送展开的函数、调用顺序、相关全局变量和寄存器摘要。核对时还会发送作答。<br />
      {provider.model}　{provider.base_url}</p>
    <div className="lesson-modes" role="group" aria-label="精读视角与练习">
      {(Object.keys(modes) as Mode[]).map((id) => <button type="button" key={id} aria-pressed={mode === id}
        disabled={waiting} onClick={() => { setMode(id); setError(''); }}>{modes[id]}</button>)}
    </div>
    {mode === 'why' && <div className="lesson-change">
      <select aria-label="改动方式" value={change} disabled={waiting} onChange={(e) => setChange(e.target.value as Change)}>
        {Object.entries(changes).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
      </select>
      {target ? cite(target, 0) : <span className="muted">请点击切片中的语句</span>}
    </div>}
    {(!result || mode === 'why') && <div className="lesson-start">
      <p>{{ flow: '从输入开始，顺着每一步看数据如何改变、最终流向哪里。', engineering: '检查寄存器副作用、共享读写、编译器优化与边界假设。',
        why: '在源码中点击一条语句，推演改变它后可能出现的故障。', blank: '遮住 2–3 条关键语句。用自己的话或等价代码补全逻辑。',
        trace: '按给定的初始条件，逐步写下关键变量的值，再对照解析。' }[mode]}</p>
      <button className="button primary" disabled={waiting || (mode === 'why' && !target)} onClick={generate}>
        {waiting ? '正在处理…' : mode === 'why' ? '推演改动' : mode === 'blank' || mode === 'trace' ? '生成练习' : '生成讲解'}
      </button>
    </div>}
    {error && (
      <div className="lesson-error" role="alert">
        <p className="error-text">{error}</p>
        {errorStatus === 413 && onDepth && spec.depth > 1 && (
          <button type="button" className="button" disabled={waiting} onClick={() => onDepth(spec.depth - 1)}>
            降为深度 {spec.depth - 1}
          </button>
        )}
      </div>
    )}
    {response && <div className="lesson-result selectable">
      <p className="sub">{response.cached ? '本机缓存' : 'AI 生成'} · 已校验源码位置，结论仍需核实</p>
      {'sections' in response.result ? <>
        {mode === 'why' && <h3>{question}</h3>}
        {response.result.sections.map((section, i) => <article key={i}>
          <h3>{section.title}</h3><p>{section.detail}</p><div className="citations">{section.refs.map(cite)}</div>
        </article>)}
        <button className="button" disabled={waiting || saved.includes(response.id)} onClick={() => {
          const { sections } = response.result as Explanation;
          save(response.id, [mode === 'why' ? question : '', ...sections.map((s) =>
            `${s.title}\n${s.detail}\n${s.refs.map(location).join('、')}`)].filter(Boolean).join('\n\n'));
        }}>{saved.includes(response.id) ? '已存入笔记' : '存入精读笔记'}</button>
      </> : <Exercise key={response.id} url={url} spec={spec} lessonId={response.id} data={response.result}
        draft={attempts[response.id]} update={(draft) => setAttempts((old) => ({ ...old, [response.id]: draft }))}
        cite={cite} onMask={onMask} save={save} saved={saved} waiting={waiting} attempt={attempt} />}
    </div>}
  </>;
}

interface ExerciseProps {
  draft?: { answers: string[]; grade?: Grade };
  update: (draft: { answers: string[]; grade?: Grade }) => void;
  data: Blanks | Trace;
  url: string;
  spec: Spec;
  lessonId: string;
  onMask: Props['onMask'];
  cite: (ref: Ref, index: number) => React.ReactNode;
  attempt: (action: () => Promise<void>) => Promise<void>;
  waiting: boolean;
  save: (id: string, text: string) => void;
  saved: string[];
}

function Exercise({ data, spec, lessonId, url, onMask, cite, waiting, attempt, save, saved, draft, update }: ExerciseProps) {
  const blank = 'blanks' in data;
  const items = blank ? data.blanks : data.checkpoints;
  const { answers, grade } = draft ?? { answers: items.map(() => '') };
  useEffect(() => {
    if (!blank || grade) return;
    onMask(data.blanks.map((b) => b.at));
    return () => onMask([]);
  }, [blank, data, grade, onMask]);
  const check = () => void attempt(async () => {
    const grade = await send<Grade>('POST', `${url}/grade`, { slice: spec, lesson_id: lessonId, mode: blank ? 'blank' : 'trace', answers });
    update({ answers, grade });
  });
  const noteId = JSON.stringify([lessonId, answers]);
  return <>
    <p>{blank ? '点击文件位置查看遮罩。可写等价代码，也可以描述逻辑。' : data.scenario}</p>
    {items.map((item, index) => <article key={index}>
      <div className="citations"><strong>{blank ? '填空' : '步骤'} {index + 1}</strong>{cite(item.at, index)}</div>
      <label>{'hint' in item ? item.hint : `${item.variable} 执行后的值`}
        <textarea rows={2} value={answers[index]} maxLength={1600} disabled={waiting || !!grade} spellCheck={false}
          onChange={(event) => update({ answers: answers.map((value, i) => index === i ? event.target.value : value) })} />
      </label>
      {grade && <div className="review">
        <strong>{verdicts[grade.reviews[index].verdict]}</strong>
        <p>{grade.reviews[index].feedback}</p>
        <p className={blank ? 'mono' : 'muted'}>{grade.solutions[index]}</p>
      </div>}
    </article>)}
    {!grade ? <button className="button primary" disabled={waiting || answers.some((s) => !s.trim())} onClick={check}>
      {waiting ? '正在核对…' : '提交并核对'}</button> : <div className="citations">
        <button className="button" disabled={waiting || saved.includes(noteId)} onClick={() => save(noteId,
          [blank ? '' : data.scenario, ...items.map((item, i) => [location(item.at), 'hint' in item ? item.hint : item.variable,
            `我的作答　${answers[i]}`, `参考　${grade.solutions[i]}`, grade.reviews[i].feedback].join('\n'))].filter(Boolean).join('\n\n'))}>
          {saved.includes(noteId) ? '已存入笔记' : '存入精读笔记'}</button>
        <button className="text-button" disabled={waiting} onClick={() => update({ answers: items.map(() => '') })}>重新作答</button>
        {grade.cached && <span className="sub">批改来自缓存</span>}
    </div>}
  </>;
}
