import { forwardRef, useEffect, useState, type ImgHTMLAttributes, type SyntheticEvent } from 'react'
import { ImageOff } from 'lucide-react'

type LazyThumbProps = ImgHTMLAttributes<HTMLImageElement> & {
  fallbackLabel?: string
}

function stripObjectFitClasses(className = '') {
  return className
    .split(/\s+/)
    .filter((token) => token && !token.startsWith('object-') && !token.startsWith('group-hover:scale'))
    .join(' ')
}

const LazyThumb = forwardRef<HTMLImageElement, LazyThumbProps>(function LazyThumb(
  {
    loading = 'lazy',
    decoding = 'async',
    src,
    alt,
    className,
    onError,
    fallbackLabel = '暂无画面',
    ...props
  },
  ref,
) {
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    setFailed(false)
  }, [src])

  const handleError = (event: SyntheticEvent<HTMLImageElement, Event>) => {
    setFailed(true)
    onError?.(event)
  }

  if (!src || failed) {
    return (
      <div
        role="img"
        aria-label={alt || fallbackLabel}
        data-lazy-thumb-fallback="true"
        className={`flex flex-col items-center justify-center gap-1.5 overflow-hidden bg-slate-100 px-2 text-center text-slate-400 select-none ${stripObjectFitClasses(className)}`}
      >
        <ImageOff size={20} className="shrink-0 opacity-75" aria-hidden="true" />
        <span className="max-w-full truncate text-[10px] font-bold leading-tight text-slate-400">
          {fallbackLabel}
        </span>
      </div>
    )
  }

  return (
    <img
      ref={ref}
      src={src}
      alt={alt}
      className={className}
      loading={loading}
      decoding={decoding}
      onError={handleError}
      {...props}
    />
  )
})

export default LazyThumb
