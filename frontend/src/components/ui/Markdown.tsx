import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

interface MarkdownProps {
  children: string
  className?: string
}

/** Renders Markdown text styled with the app's design tokens. */
export default function Markdown({ children, className }: MarkdownProps) {
  return (
    <div className={`text-sm text-on-surface-variant leading-relaxed space-y-3 ${className ?? ''}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => <h1 className="text-lg font-bold text-on-surface mt-4 mb-1">{children}</h1>,
          h2: ({ children }) => <h2 className="text-base font-bold text-on-surface mt-4 mb-1">{children}</h2>,
          h3: ({ children }) => <h3 className="text-sm font-bold text-on-surface mt-3 mb-1">{children}</h3>,
          h4: ({ children }) => <h4 className="text-sm font-bold text-on-surface mt-3 mb-1">{children}</h4>,
          p: ({ children }) => <p>{children}</p>,
          ul: ({ children }) => <ul className="list-disc pl-5 space-y-1">{children}</ul>,
          ol: ({ children }) => <ol className="list-decimal pl-5 space-y-1">{children}</ol>,
          li: ({ children }) => <li>{children}</li>,
          strong: ({ children }) => <strong className="font-bold text-on-surface">{children}</strong>,
          em: ({ children }) => <em className="italic">{children}</em>,
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noopener noreferrer" className="text-primary hover:underline">
              {children}
            </a>
          ),
          blockquote: ({ children }) => (
            <blockquote className="border-l-4 border-outline-variant pl-3 italic">{children}</blockquote>
          ),
          code: ({ children }) => (
            <code className="bg-surface-container-lowest px-1 py-0.5 rounded text-xs font-mono">{children}</code>
          ),
          hr: () => <hr className="border-outline-variant" />,
          table: ({ children }) => (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">{children}</table>
            </div>
          ),
          th: ({ children }) => <th className="border border-outline-variant px-2 py-1 font-bold text-on-surface">{children}</th>,
          td: ({ children }) => <td className="border border-outline-variant px-2 py-1">{children}</td>,
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  )
}
