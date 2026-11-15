import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

export default function Markdown({ children, className = '' }: { children: string; className?: string }) {
  return (
    <div className={`prose-alfred select-text ${className}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children: c }) => (
            <a href={href} target="_blank" rel="noreferrer">
              {c}
            </a>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}

/** Loading placeholder shaped like a page of prose. */
export function ProseSkeleton({ lines = 7 }: { lines?: number }) {
  const widths = [92, 100, 86, 97, 74, 100, 63, 88, 95, 52];
  return (
    <div className="flex max-w-[68ch] flex-col gap-3" aria-label="Loading">
      <div className="skeleton mb-3 h-7 w-[55%]" />
      {Array.from({ length: lines }).map((_, i) => (
        <div key={i} className="skeleton h-3.5" style={{ width: `${widths[i % widths.length]}%` }} />
      ))}
    </div>
  );
}
