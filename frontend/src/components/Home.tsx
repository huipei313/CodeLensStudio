import type { Job, Overview, Project, Severity } from '../types';
import { runCommand } from '../commands';
import { baseName, kindTone, LANGUAGE, SEVERITY_LABEL } from '../labels';
import { Icon } from './Icon';
import { ProjectRow } from './TopBar';

interface WelcomeProps {
  projects: Project[];
  onOpen: (project: Project) => void;
  onRemove: (project: Project) => void;
}

export function Welcome({ projects, onOpen, onRemove }: WelcomeProps) {
  return (
    <div className="workbench-pane">
      <div className="workbench-welcome">
        <header className="welcome-head">
          <img src="/icon.svg" alt="" width={36} height={36} />
          <div>
            <h1>CodeLens Studio</h1>
            <p className="muted">C / C++ / Java / Python 嵌入式与系统代码静态剖析工作台 · 目标工程严格只读</p>
          </div>
        </header>
        <div className="welcome-grid">
          <section className="wb-card">
            <div className="wb-card-head">
              <h2>开始</h2>
            </div>
            <div className="start-list">
              <button type="button" className="start-tile" onClick={() => runCommand('file.open')}>
                <span className="start-icon"><Icon name="folder" size={16} /></span>
                <span className="grow">
                  <strong>打开本地工程目录</strong>
                  <span className="sub">只读扫描 C、C++、Java、Python 与启动汇编</span>
                </span>
                <kbd>Ctrl+O</kbd>
              </button>
              <button type="button" className="start-tile" onClick={() => runCommand('file.github')}>
                <span className="start-icon"><Icon name="repo" size={16} /></span>
                <span className="grow">
                  <strong>克隆 GitHub 仓库</strong>
                  <span className="sub">浅克隆公开仓库到本机缓存目录</span>
                </span>
              </button>
              <button type="button" className="start-tile" onClick={() => runCommand('app.palette')}>
                <span className="start-icon"><Icon name="search" size={16} /></span>
                <span className="grow">
                  <strong>命令与符号面板</strong>
                  <span className="sub">快速执行命令或跳转文件、符号、行号</span>
                </span>
                <kbd>Ctrl+Shift+P</kbd>
              </button>
              <button type="button" className="start-tile" onClick={() => runCommand('app.settings')}>
                <span className="start-icon"><Icon name="settings" size={16} /></span>
                <span className="grow">
                  <strong>首选项与 AI 模型</strong>
                  <span className="sub">外观主题、编辑器字号、本地数据与模型配置</span>
                </span>
                <kbd>Ctrl+,</kbd>
              </button>
            </div>
            <div className="wb-card-sub">
              <h3>常用快捷键</h3>
              <div className="keymap-grid">
                <div><kbd>Ctrl+P</kbd><span>跳转文件/符号</span></div>
                <div><kbd>Ctrl+Shift+F</kbd><span>全文检索</span></div>
                <div><kbd>[</kbd> / <kbd>]</kbd><span>切片单步</span></div>
                <div><kbd>F12</kbd><span>转到定义</span></div>
              </div>
            </div>
          </section>
          <section className="wb-card">
            <div className="wb-card-head">
              <h2>最近工程</h2>
              {projects.length > 0 && <span className="count">{projects.length}</span>}
            </div>
            {projects.length === 0 ? (
              <div className="empty-box">
                <Icon name="folder" size={20} />
                <p>暂无最近工程</p>
                <span className="sub">打开过的工程会记录在这里，不会向目标目录写入任何文件。</span>
              </div>
            ) : (
              <div className="recent">
                {projects.slice(0, 12).map((project) => (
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
      </div>
    </div>
  );
}

export function Progress({ job, onDismiss }: { job: Job; onDismiss: () => void }) {
  if (job.status === 'error') {
    return (
      <div className="workbench-pane centered">
        <div className="task-card">
          <div className="task-head error">
            <Icon name="warning" size={18} />
            <h1>导入没有完成</h1>
          </div>
          <p className="error-text selectable">{job.error}</p>
          <div className="task-actions">
            <button type="button" className="button primary" onClick={onDismiss}>
              返回工作台
            </button>
          </div>
        </div>
      </div>
    );
  }
  const known = job.total > 0;
  const percent = known ? Math.min(100, Math.round((job.done / job.total) * 100)) : 0;
  return (
    <div className="workbench-pane centered" role="status">
      <div className="task-card">
        <div className="task-head">
          <h1>正在分析工程</h1>
          {known && <span className="mono sub">{job.done} / {job.total}</span>}
        </div>
        <p className="muted">{job.stage}</p>
        <div className="progress-track">
          <div
            className={`progress-fill${known ? '' : ' indeterminate'}`}
            style={known ? { width: `${percent}%` } : undefined}
          />
        </div>
      </div>
    </div>
  );
}

interface SummaryProps {
  overview: Overview;
  onView: (view: 'entries' | 'audit', tab?: 'entries' | 'modules') => void;
  onSearch: () => void;
  onOpenSlice: (entry: { id: string; name: string }) => void;
}

export function Summary({ overview, onView, onSearch, onOpenSlice }: SummaryProps) {
  const { stats, project, audit, entries, modules } = overview;
  const visible = entries.filter((entry) => entry.noise === null);
  const coreFunctions = modules
    .flatMap((mod) => mod.functions.filter((fn) => fn.role === 'core').map((fn) => ({ ...fn, module: mod.file })))
    .sort((a, b) => b.reach - a.reach || b.lines - a.lines);
  const count = (...kinds: string[]) => visible.filter((entry) => kinds.includes(entry.kind)).length;
  const risks = (Object.keys(SEVERITY_LABEL) as Severity[]).filter((level) => audit[level] > 0);
  const languages = Object.entries(stats.languages)
    .map(([id, files]) => `${LANGUAGE[id] ?? id} ${files}`)
    .join(' · ');

  return (
    <div className="workbench-pane">
      <div className="dashboard">
        <header className="dashboard-head">
          <span className="dash-icon">
            <Icon name={project.kind === 'github' ? 'repo' : 'folder'} size={20} />
          </span>
          <div className="dash-meta grow">
            <h1>{project.name}</h1>
            <p className="mono sub selectable dash-path" title={project.origin || project.root}>
              <span className="clip">{project.origin || project.root}</span>
              {project.revision && <span className="tag commit">{project.revision.slice(0, 10)}</span>}
            </p>
          </div>
          <div className="dash-actions">
            <button type="button" className="button primary" onClick={() => onView('entries')}>
              <Icon name="slice" size={14} />执行主干
            </button>
            <button type="button" className="button" onClick={() => onView('audit')}>
              <Icon name="shield" size={14} />安全审计
            </button>
            <button type="button" className="button" onClick={onSearch}>
              <Icon name="search" size={14} />全文搜索
            </button>
            <button type="button" className="button" onClick={() => runCommand('file.rescan')}>
              <Icon name="refresh" size={14} />重新分析
            </button>
          </div>
        </header>

        <section className="metric-grid" aria-label="工程指标">
          <div className="metric-card">
            <span className="metric-label">业务代码</span>
            <strong className="metric-value">{stats.user_files} <small>文件</small></strong>
            <span className="sub">
              {stats.user_functions} 个用户函数
              {stats.files > stats.user_files && ` · 已隐藏 ${stats.files - stats.user_files} 个样板文件`}
            </span>
          </div>
          <div className="metric-card">
            <span className="metric-label">源文件规模</span>
            <strong className="metric-value">{stats.lines.toLocaleString('zh-CN')} <small>行</small></strong>
            <span className="sub">{stats.files} 个文件{languages ? ` · ${languages}` : ''}</span>
          </div>
          <div className="metric-card">
            <span className="metric-label">执行主干入口</span>
            <strong className="metric-value">{visible.length} <small>入口</small></strong>
            <span className="sub">主程序 {count('main')} · 中断/回调 {count('isr', 'callback')} · 任务 {count('task', 'timer')}</span>
          </div>
          <div className="metric-card">
            <span className="metric-label">代码安全审计</span>
            {risks.length > 0 ? (
              <>
                <strong className="metric-value">{audit.high + audit.medium + audit.low} <small>提示</small></strong>
                <div className="chips">
                  {audit.high > 0 && <span className="chip fault">高 {audit.high}</span>}
                  {audit.medium > 0 && <span className="chip isr">中 {audit.medium}</span>}
                  {audit.low > 0 && <span className="chip">低 {audit.low}</span>}
                </div>
              </>
            ) : (
              <>
                <strong className="metric-value ok">0 <small>风险</small></strong>
                <span className="sub">未发现匹配规则的风险点</span>
              </>
            )}
          </div>
        </section>

        {visible.length > 0 && (
          <section className="wb-card">
            <div className="wb-card-head">
              <h2>快捷执行入口</h2>
              <button type="button" className="text-button" onClick={() => onView('entries')}>
                查看全部 {visible.length} 项
              </button>
            </div>
            <div className="entry-grid">
              {visible.slice(0, 8).map((entry) => (
                <button type="button" key={entry.id} className="row entry" onClick={() => onOpenSlice(entry)}>
                  <span className={`dot ${kindTone(entry.kind)}`} />
                  <span className="mono clip grow">{entry.name}</span>
                  <span className="tag">{entry.kind_label}</span>
                  <span className="sub clip entry-loc">{baseName(entry.file)}:{entry.start}</span>
                  <span className="count" title="可达用户函数数量">{entry.reach}</span>
                </button>
              ))}
            </div>
          </section>
        )}

        {coreFunctions.length > 0 && (
          <section className="wb-card">
            <div className="wb-card-head">
              <h2>核心功能模块</h2>
              <button type="button" className="text-button" onClick={() => onView('entries', 'modules')}>
                查看全部 {coreFunctions.length} 项
              </button>
            </div>
            <div className="entry-grid">
              {coreFunctions.slice(0, 8).map((fn) => {
                const isr = fn.sides.includes('isr');
                const thread = fn.sides.includes('thread');
                const dot = isr && thread ? 'isr' : isr ? 'isr' : thread ? 'thread' : '';
                return (
                  <button key={fn.id} type="button" className="row entry" onClick={() => onOpenSlice(fn)}>
                    <span className={`dot${dot ? ` ${dot}` : ''}`} />
                    <span className="mono clip grow">{fn.name}</span>
                    <span className="tag">{isr && thread ? '双上下文' : isr ? '中断' : thread ? '主循环' : `${fn.lines} 行`}</span>
                    <span className="sub clip entry-loc">{baseName(fn.module)}:{fn.start}</span>
                    <span className="count" title="可达用户函数数量">{fn.reach}</span>
                  </button>
                );
              })}
            </div>
          </section>
        )}

        {stats.syntax_warnings.length > 0 && (
          <details className="diag-box">
            <summary>{stats.syntax_warnings.length} 个业务文件含有无法完全识别的语法，结果可能不完整</summary>
            <ul className="mono selectable">
              {stats.syntax_warnings.map((path) => (
                <li key={path}>{path}</li>
              ))}
            </ul>
          </details>
        )}
        {stats.skipped.length > 0 && (
          <details className="diag-box">
            <summary>跳过了 {stats.skipped.length} 个文件或目录</summary>
            <ul className="mono selectable">
              {stats.skipped.map((item) => (
                <li key={item.path}>
                  {item.path}（{item.reason}）
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </div>
  );
}
