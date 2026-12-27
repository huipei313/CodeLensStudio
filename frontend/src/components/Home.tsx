import type { Job, Overview, Project, Severity } from '../types';
import { SEVERITY_LABEL } from '../labels';
import { Icon } from './Icon';

interface WelcomeProps {
  projects: Project[];
  onImport: (mode: 'local' | 'github') => void;
  onOpen: (project: Project) => void;
}

export function Welcome({ projects, onImport, onOpen }: WelcomeProps) {
  return (
    <div className="home">
      <h1>打开一个项目开始读码</h1>
      <p className="muted">从 main 或任意一路中断出发，沿真实调用顺序阅读跨文件的执行路径。支持 C、C++ 和 Python。</p>
      <div className="home-actions">
        <button type="button" className="button primary" onClick={() => onImport('local')}>
          <Icon name="folder" />
          打开本地目录
        </button>
        <button type="button" className="button" onClick={() => onImport('github')}>
          <Icon name="repo" />
          导入 GitHub 仓库
        </button>
      </div>
      {projects.length > 0 && (
        <>
          <h2>最近的项目</h2>
          <div className="recent">
            {projects.slice(0, 8).map((project) => (
              <button type="button" className="row" key={project.id} onClick={() => onOpen(project)}>
                <Icon name={project.kind === 'github' ? 'repo' : 'folder'} />
                <span className="grow">
                  <span className="clip">{project.name}</span>
                  <span className="sub clip">{project.origin || project.root}</span>
                </span>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

export function Progress({ job, onDismiss }: { job: Job; onDismiss: () => void }) {
  if (job.status === 'error') {
    return (
      <div className="home">
        <h1>导入没有完成</h1>
        <p className="error-text">{job.error}</p>
        <div className="home-actions">
          <button type="button" className="button" onClick={onDismiss}>
            返回
          </button>
        </div>
      </div>
    );
  }
  return (
    <div className="home" role="status">
      <h1>正在分析项目</h1>
      <p className="muted">
        {job.stage}
        {job.total > 0 && ` ${job.done} / ${job.total}`}
      </p>
      <progress value={job.total > 0 ? job.done : undefined} max={job.total || undefined} />
    </div>
  );
}

const LANGUAGE: Record<string, string> = { c: 'C', cpp: 'C++', python: 'Python', asm: '汇编' };

interface SummaryProps {
  overview: Overview;
  onTab: (tab: 'entries' | 'files' | 'audit') => void;
}

export function Summary({ overview, onTab }: SummaryProps) {
  const { stats, project, audit, entries } = overview;
  const visible = entries.filter((entry) => entry.noise === null);
  const count = (...kinds: string[]) => visible.filter((entry) => kinds.includes(entry.kind)).length;
  const risks = (Object.keys(SEVERITY_LABEL) as Severity[]).filter((level) => audit[level] > 0);
  return (
    <div className="home">
      <h1>{project.name}</h1>
      <p className="muted wrap">
        {project.origin || project.root}
        {project.revision && ` · ${project.revision.slice(0, 10)}`}
      </p>
      <dl className="facts">
        <div>
          <dt>业务代码</dt>
          <dd>
            {stats.user_files} 个文件，{stats.user_functions} 个函数
          </dd>
        </div>
        <div>
          <dt>全部源文件</dt>
          <dd>
            {stats.files} 个，{stats.lines.toLocaleString('zh-CN')} 行（
            {Object.entries(stats.languages)
              .map(([id, files]) => `${LANGUAGE[id] ?? id} ${files}`)
              .join('、')}
            ）
          </dd>
        </div>
        <div>
          <dt>程序入口</dt>
          <dd>
            主程序 {count('main')}，中断与回调 {count('isr', 'callback')}，任务 {count('task', 'timer')}
          </dd>
        </div>
        <div>
          <dt>安全审计</dt>
          <dd>
            {risks.length > 0 ? risks.map((l) => `${SEVERITY_LABEL[l]}风险 ${audit[l]}`).join('，') : '没有发现风险点'}
          </dd>
        </div>
      </dl>
      <div className="home-actions">
        <button type="button" className="button primary" onClick={() => onTab('entries')}>
          选择入口生成切片
        </button>
        <button type="button" className="button" onClick={() => onTab('audit')}>
          查看安全审计
        </button>
      </div>
      {stats.syntax_warnings.length > 0 && (
        <details>
          <summary>{stats.syntax_warnings.length} 个业务文件含有无法完全识别的语法，结果可能不完整</summary>
          <ul className="mono">
            {stats.syntax_warnings.map((path) => (
              <li key={path}>{path}</li>
            ))}
          </ul>
        </details>
      )}
      {stats.skipped.length > 0 && (
        <details>
          <summary>跳过了 {stats.skipped.length} 个文件或目录</summary>
          <ul className="mono">
            {stats.skipped.map((item) => (
              <li key={item.path}>
                {item.path}（{item.reason}）
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
