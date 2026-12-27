import type { Job, Overview, Project, Severity } from '../types';
import { runCommand } from '../commands';
import { LANGUAGE, SEVERITY_LABEL } from '../labels';
import { Icon } from './Icon';
import { ProjectRow } from './TopBar';

interface WelcomeProps {
  projects: Project[];
  onOpen: (project: Project) => void;
  onRemove: (project: Project) => void;
}

export function Welcome({ projects, onOpen, onRemove }: WelcomeProps) {
  return (
    <div className="home welcome">
      <section>
        <h1>打开一个项目开始读码</h1>
        <p className="muted">从 main 或任意一路中断出发，沿真实调用顺序阅读跨文件的执行路径。支持 C、C++ 和 Python。</p>
        <div className="start-list">
          <button type="button" onClick={() => runCommand('file.open')}>
            <Icon name="folder" />
            <span className="grow">打开本地目录</span>
            <kbd>Ctrl+O</kbd>
          </button>
          <button type="button" onClick={() => runCommand('file.github')}>
            <Icon name="repo" />
            <span className="grow">导入 GitHub 仓库</span>
          </button>
          <button type="button" onClick={() => runCommand('app.palette')}>
            <Icon name="search" />
            <span className="grow">查看所有命令</span>
            <kbd>Ctrl+Shift+P</kbd>
          </button>
          <button type="button" onClick={() => runCommand('app.settings')}>
            <Icon name="settings" />
            <span className="grow">设置</span>
            <kbd>Ctrl+,</kbd>
          </button>
        </div>
      </section>
      <section>
        <h2>最近的项目</h2>
        {projects.length === 0 ? (
          <p className="muted">打开过的项目会列在这里。工程目录只读，不会写入任何文件。</p>
        ) : (
          <div className="recent">
            {projects.slice(0, 10).map((project) => (
              <ProjectRow
                key={project.id}
                project={project}
                onOpen={() => onOpen(project)}
                onRemove={() => onRemove(project)}
              />
            ))}
          </div>
        )}
      </section>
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

interface SummaryProps {
  overview: Overview;
  onView: (view: 'entries' | 'audit') => void;
}

export function Summary({ overview, onView }: SummaryProps) {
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
        <button type="button" className="button primary" onClick={() => onView('entries')}>
          选择入口生成切片
        </button>
        <button type="button" className="button" onClick={() => onView('audit')}>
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
