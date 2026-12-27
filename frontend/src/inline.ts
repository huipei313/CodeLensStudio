import type { FunctionView, Guard, SliceNode } from './types';

/** A call that can be opened in place, either from a slice or from a function's own call list. */
export interface InlineCall {
  key: string;
  function: string;
  name: string;
  file: string;
  start: number;
  end: number;
  /** Last line of each call expression; the callee opens below it. */
  lines: number[];
  guards: Guard[];
  via: string[];
  inferred: boolean;
  /** Undefined means the calls have to be looked up when the callee is opened. */
  children?: InlineCall[];
}

export function callsFromSlice(node: SliceNode): InlineCall[] {
  return node.children.flatMap((child) =>
    child.function && child.file
      ? [
          {
            key: child.function,
            function: child.function,
            name: child.name,
            file: child.file,
            start: child.start,
            end: child.end,
            lines: child.call_ends,
            guards: child.guards,
            via: child.via,
            inferred: child.inferred,
            children: child.state === 'open' || child.state === 'leaf' ? callsFromSlice(child) : undefined,
          },
        ]
      : [],
  );
}

export function callsFromFunction(view: FunctionView, hidden: ReadonlySet<string>): InlineCall[] {
  return view.callees.flatMap((callee) =>
    callee.id && callee.file && !callee.dead && !(callee.noise && hidden.has(callee.noise))
      ? [
          {
            key: callee.id,
            function: callee.id,
            name: callee.name,
            file: callee.file,
            start: callee.start,
            end: callee.end,
            lines: callee.lines,
            guards: [],
            via: callee.via_macro ? [callee.via_macro] : [],
            inferred: callee.inferred,
          },
        ]
      : [],
  );
}

export const openKey = (call: InlineCall, line: number) => `${line}|${call.key}`;
