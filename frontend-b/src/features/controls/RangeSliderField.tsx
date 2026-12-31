import { useEffect, useRef, useState } from 'react'

type RangeSliderFieldProps = {
  label: string
  value: number
  min: number
  max: number
  step: number
  defaultValue: number
  onChange: (value: number) => void
  helperText?: string
  formatValue?: (value: number) => string
  accentClassName?: string
  valueClassName?: string
  inputClassName?: string
  disabled?: boolean
  showReset?: boolean
  showFilledTrack?: boolean
  trackFillColor?: string
  showNumberInput?: boolean
  numberInputClassName?: string
}

export function RangeSliderField({
  label,
  value,
  min,
  max,
  step,
  defaultValue,
  onChange,
  helperText,
  formatValue = (nextValue) => String(nextValue),
  accentClassName = 'accent-purple-500',
  valueClassName = 'text-purple-600',
  inputClassName = 'bg-gray-200 h-1.5 rounded-lg',
  disabled = false,
  showReset = true,
  showFilledTrack = false,
  trackFillColor = '#8b5cf6',
  showNumberInput = false,
  numberInputClassName = '',
}: RangeSliderFieldProps) {
  const progress = Math.max(0, Math.min(100, ((value - min) / (max - min)) * 100))
  const [numberDraft, setNumberDraft] = useState(String(value))
  const [isEditingNumber, setIsEditingNumber] = useState(false)
  const skipNextNumberCommitRef = useRef(false)

  useEffect(() => {
    if (!isEditingNumber) setNumberDraft(String(value))
  }, [isEditingNumber, value])

  const commitNumberDraft = () => {
    const next = Number(numberDraft)
    if (numberDraft.trim() && Number.isFinite(next)) {
      const clamped = Math.max(min, Math.min(max, next))
      onChange(clamped)
      setNumberDraft(String(clamped))
      return
    }
    setNumberDraft(String(value))
  }

  return (
    <div>
      <label className={`mb-2 flex justify-between text-xs font-semibold ${disabled ? 'text-gray-400' : 'text-gray-500'}`}>
        <span>{label}</span>
        <span className="flex items-center gap-2">
          <span className={valueClassName}>{formatValue(value)}</span>
          {showReset && (
            <button
              type="button"
              disabled={disabled}
              onClick={() => onChange(defaultValue)}
              className={`relative inline-flex h-6 w-6 items-center justify-center rounded-full border bg-white text-[10px] transition after:absolute after:bottom-0 after:right-0 after:h-11 after:w-11 after:content-[''] ${
                disabled
                  ? 'cursor-not-allowed border-gray-200 text-gray-300'
                  : 'border-gray-200 text-gray-400 hover:border-purple-300 hover:text-purple-600'
              }`}
              aria-label={`重置${label}`}
            >
              <i className="fa-solid fa-rotate-right"></i>
            </button>
          )}
        </span>
      </label>
      {showNumberInput ? (
        <div className="flex items-center gap-3">
          <input
            type="range"
            className={`min-w-0 flex-1 appearance-none ${accentClassName} ${inputClassName}`}
            style={showFilledTrack ? {
              background: `linear-gradient(to right, ${trackFillColor} 0%, ${trackFillColor} ${progress}%, #e2e8f0 ${progress}%, #e2e8f0 100%)`,
              backgroundPosition: 'center',
              backgroundRepeat: 'no-repeat',
              backgroundSize: '100% 6px',
            } : undefined}
            min={min}
            max={max}
            step={step}
            value={value}
            disabled={disabled}
            onChange={(event) => onChange(Number(event.target.value))}
          />
          <input
            type="number"
            min={min}
            max={max}
            step={step}
            value={numberDraft}
            disabled={disabled}
            onFocus={() => {
              setIsEditingNumber(true)
              setNumberDraft(String(value))
            }}
            onChange={(event) => setNumberDraft(event.target.value)}
            onBlur={() => {
              if (skipNextNumberCommitRef.current) {
                skipNextNumberCommitRef.current = false
                setNumberDraft(String(value))
              } else {
                commitNumberDraft()
              }
              setIsEditingNumber(false)
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.currentTarget.blur()
              } else if (event.key === 'Escape') {
                skipNextNumberCommitRef.current = true
                setNumberDraft(String(value))
                event.currentTarget.blur()
              }
            }}
            className={`h-9 w-20 rounded-lg border border-gray-200 bg-white px-2 text-center text-xs font-semibold text-gray-700 [appearance:textfield] focus:border-purple-500 focus:outline-none focus:ring-2 focus:ring-purple-500/20 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none ${numberInputClassName}`}
          />
        </div>
      ) : (
        <input
          type="range"
          className={`w-full appearance-none ${accentClassName} ${inputClassName}`}
          style={showFilledTrack ? {
            background: `linear-gradient(to right, ${trackFillColor} 0%, ${trackFillColor} ${progress}%, #e2e8f0 ${progress}%, #e2e8f0 100%)`,
            backgroundPosition: 'center',
            backgroundRepeat: 'no-repeat',
            backgroundSize: '100% 6px',
          } : undefined}
          min={min}
          max={max}
          step={step}
          value={value}
          disabled={disabled}
          onChange={(event) => onChange(Number(event.target.value))}
        />
      )}
      {helperText && <p className="mt-2 text-[11px] text-gray-400">{helperText}</p>}
    </div>
  )
}
