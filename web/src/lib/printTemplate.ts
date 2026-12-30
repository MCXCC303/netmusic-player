export const TEMPLATE_MAX_LENGTH = 20000;

export const DEFAULT_PUBLISHED_TEMPLATE = [
  '<text>',
  '今日歌单：',
  '</text>',
  '<tracks>',
  '{title} - {artists}',
  '时长：{duration}（{duration_seconds} 秒）',
  '链接：{url}',
  '</tracks>',
  '',
].join('\n');

export const DEFAULT_WITHDRAWN_TEMPLATE = [
  '<text>',
  '最近这些歌已经过期了：',
  '</text>',
  '<tracks>',
  '{title} - {artists}',
  '时长：{duration}（{duration_seconds} 秒）',
  '链接：{url}',
  '</tracks>',
  '',
].join('\n');

type TemplateNode =
  | { kind: 'literal'; text: string }
  | { kind: 'text'; text: string }
  | { kind: 'tracks'; text: string };

const KNOWN_TAG_RE = /<(\/?)(text|tracks)(?:\s[^<>]*?)?>/gi;
const TAG_ONLY_LINE_RE = /^[ \t]*(<\/?(?:text|tracks)(?:\s[^<>\n]*)?>)[ \t]*(?:\r?\n|$)/gm;

function stripTagOnlyLines(template: string): string {
  return template.replace(TAG_ONLY_LINE_RE, '$1');
}

export function parsePrintTemplate(template: string): TemplateNode[] {
  const source = stripTagOnlyLines(template);
  const nodes: TemplateNode[] = [];
  let literalParts: string[] = [];
  let blockParts: string[] = [];
  let openName: 'text' | 'tracks' | null = null;
  let index = 0;
  const flushLiteral = () => {
    if (literalParts.length === 0) return;
    const text = literalParts.join('');
    literalParts = [];
    if (text) nodes.push({ kind: 'literal', text });
  };
  KNOWN_TAG_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = KNOWN_TAG_RE.exec(source)) !== null) {
    const literal = source.slice(index, match.index);
    const tag = match[2].toLowerCase() as 'text' | 'tracks';
    const closing = match[1] === '/';
    index = match.index + match[0].length;
    if (openName === null) {
      literalParts.push(literal);
      if (closing) throw new Error(`Unexpected closing tag </${tag}>`);
      flushLiteral();
      openName = tag;
      blockParts = [];
    } else {
      if (!closing) throw new Error(`Tag <${tag}> cannot be nested inside <${openName}>`);
      if (tag !== openName) throw new Error(`Mismatched closing tag </${tag}>; expected </${openName}>`);
      blockParts.push(literal);
      const inner = blockParts.join('');
      nodes.push({ kind: openName, text: inner });
      openName = null;
      blockParts = [];
    }
  }
  if (openName !== null) throw new Error(`Unclosed <${openName}> tag`);
  literalParts.push(source.slice(index));
  flushLiteral();
  return nodes;
}

export function validateTemplateSyntax(template: string): string | null {
  try {
    parsePrintTemplate(template);
    return null;
  } catch (error) {
    return error instanceof Error ? error.message : String(error);
  }
}

function expandSample(text: string, sample: Record<string, string>): string {
  return text.replace(/\{([^{}]*)\}/g, (match, key: string) => {
    const normalized = key === 'file_name' ? 'filename' : key;
    return Object.prototype.hasOwnProperty.call(sample, normalized) ? sample[normalized] : match;
  });
}

function rstripNewlines(value: string): string {
  return value.replace(/\n+$/, '');
}

/** Mirror the backend section renderer for one sample track (live preview). */
export function renderTemplatePreview(template: string, sample: Record<string, string>): string {
  let nodes: TemplateNode[];
  try {
    nodes = parsePrintTemplate(template);
  } catch {
    return template;
  }
  const hasTracks = nodes.some((node) => node.kind === 'tracks');
  if (!hasTracks) {
    const content = nodes.map((node) => node.text).join('');
    return rstripNewlines(expandSample(content, sample));
  }
  const chunks = nodes.map((node) => {
    if (node.kind === 'tracks') return rstripNewlines(expandSample(node.text, sample));
    return node.text;
  });
  return chunks.join('').replace(/^\n+|\n+$/g, '');
}
