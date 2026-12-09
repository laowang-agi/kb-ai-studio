import { useMemo, useState } from 'react'
import {
  ArrowDown,
  ArrowUp,
  ChevronsDown,
  ChevronsUp,
  Copy,
  Eye,
  EyeOff,
  GripVertical,
  Lock,
  Plus,
  RotateCw,
  Trash2,
  Unlock,
} from 'lucide-react'

import type { CoverTextLayer, CoverTextLayout } from '../../api/cover'
import ConfirmDialogB from '../feedback/ConfirmDialogB'
import {
  MAX_COVER_TEXT_LAYERS,
  MAX_COVER_TEXT_LAYER_LENGTH,
  MAX_COVER_TEXT_TOTAL_LENGTH,
  addCoverTextLayer,
  duplicateCoverTextLayer,
  getRemainingCoverLiteralTextBudget,
  moveCoverTextLayer,
  removeCoverTextLayer,
  resolveCoverTextLayerText,
  restorePrimaryCoverTextLayer,
  updateCoverTextLayer,
} from './coverTextLayout'

type Props = {
  layout: CoverTextLayout
  selectedLayerId: string | null
  generatedTitle: string
  primaryTitleText?: string
  disabled?: boolean
  pureImageMode?: boolean
  onLayoutChange: (layout: CoverTextLayout) => void
  onSelectedLayerIdChange: (layerId: string | null) => void
  onPrimaryTitleTextChange?: (value: string) => void
}

function iconButtonClass(disabled: boolean) {
  return `flex h-7 min-w-7 items-center justify-center rounded-lg border px-1.5 transition ${disabled
    ? 'cursor-not-allowed border-slate-100 bg-slate-50 text-slate-300'
    : 'border-slate-200 bg-white text-slate-500 hover:border-violet-200 hover:bg-violet-50 hover:text-violet-600'}`
}

export function CoverTextLayersPanel({
  layout,
  selectedLayerId,
  generatedTitle,
  primaryTitleText = '',
  disabled = false,
  pureImageMode = false,
  onLayoutChange,
  onSelectedLayerIdChange,
  onPrimaryTitleTextChange,
}: Props) {
  const [deleteTarget, setDeleteTarget] = useState<CoverTextLayer | null>(null)
  const visualLayers = useMemo(() => [...layout.layers].reverse(), [layout.layers])
  const selected = layout.layers.find((layer) => layer.id === selectedLayerId) || null
  const hasPrimary = layout.layers.some((layer) => layer.role === 'primary')
  const controlsDisabled = disabled || pureImageMode
  const literalTextBudgetExhausted = getRemainingCoverLiteralTextBudget(layout) <= 0
  const selectedIndex = selected ? layout.layers.findIndex((layer) => layer.id === selected.id) : -1
  const otherLiteralLength = layout.layers.reduce((total, layer) => (
    layer.id !== selected?.id && layer.content.type === 'literal'
      ? total + layer.content.text.length
      : total
  ), 0)
  const selectedTextLimit = selected?.role === 'free'
    ? Math.max(0, Math.min(MAX_COVER_TEXT_LAYER_LENGTH, MAX_COVER_TEXT_TOTAL_LENGTH - otherLiteralLength))
    : MAX_COVER_TEXT_LAYER_LENGTH
  const selectedTextValue = selected
    ? (selected.role === 'primary' ? (primaryTitleText || generatedTitle) : resolveCoverTextLayerText(selected, generatedTitle))
    : ''

  const commit = (next: CoverTextLayout, preferredId?: string | null) => {
    onLayoutChange(next)
    if (preferredId !== undefined) onSelectedLayerIdChange(preferredId)
  }

  const handleAdd = () => {
    const next = addCoverTextLayer(layout, selectedLayerId)
    commit(next, next.layers[next.layers.length - 1]?.id || selectedLayerId)
  }

  const handleRestorePrimary = () => {
    const next = restorePrimaryCoverTextLayer(layout)
    commit(next, next.layers.find((layer) => layer.role === 'primary')?.id || selectedLayerId)
  }

  const updateSelected = (updater: (layer: CoverTextLayer) => CoverTextLayer) => {
    if (!selected || selected.locked) return
    commit(updateCoverTextLayer(layout, selected.id, updater))
  }

  const moveSelected = (move: 'top' | 'up' | 'down' | 'bottom') => {
    if (!selected) return
    commit(moveCoverTextLayer(layout, selected.id, move), selected.id)
  }

  const handleDuplicate = () => {
    if (!selected || selected.locked) return
    const effectiveTitle = primaryTitleText || generatedTitle
    const next = duplicateCoverTextLayer(layout, selected.id, effectiveTitle)
    const copyIndex = next.layers.findIndex((layer) => layer.id === selected.id) + 1
    commit(next, next.layers[copyIndex]?.id || selected.id)
  }

  const handleDrop = (targetId: string, sourceId: string) => {
    if (sourceId === targetId) return
    const source = layout.layers.find((layer) => layer.id === sourceId)
    const targetIndex = layout.layers.findIndex((layer) => layer.id === targetId)
    if (!source || source.locked || targetIndex < 0) return
    const layers = layout.layers.filter((layer) => layer.id !== sourceId)
    layers.splice(Math.min(targetIndex, layers.length), 0, source)
    commit({ ...layout, layers }, sourceId)
  }

  return (
    <section className={`border-b border-slate-100 px-4 py-3 ${pureImageMode ? 'bg-slate-50/60' : ''}`}>
      <div className="flex items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-[13px] font-black text-slate-800">
            <i className="fa-solid fa-layer-group text-[12px] text-violet-500" />
            文字图层
            <span className="rounded-md bg-violet-50 px-1.5 py-0.5 text-[10px] font-black text-violet-600">
              {layout.layers.length}/{MAX_COVER_TEXT_LAYERS}
            </span>
          </div>
          <p className="mt-0.5 text-[11px] text-slate-400">列表顶部的文字显示在画面最前层</p>
        </div>
        <button
          type="button"
          disabled={controlsDisabled || literalTextBudgetExhausted || layout.layers.length >= MAX_COVER_TEXT_LAYERS}
          onClick={handleAdd}
          className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-2.5 text-[11px] font-black text-violet-700 transition hover:border-violet-300 hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Plus size={12} />添加文字
        </button>
      </div>

      {pureImageMode ? (
        <div className="mt-3 rounded-lg border border-slate-200 bg-white px-3 py-2 text-[11px] font-bold text-slate-500">
          当前为仅用图片，文字图层已暂时关闭；切回“叠加文字”后会完整恢复。
        </div>
      ) : null}

      <div className={`mt-3 max-h-[164px] space-y-1.5 overflow-y-auto pr-1 custom-scrollbar ${controlsDisabled ? 'pointer-events-none opacity-60' : ''}`}>
        {visualLayers.length ? visualLayers.map((layer) => {
          const active = layer.id === selectedLayerId
          const text = (layer.role === 'primary' ? (primaryTitleText || generatedTitle) : resolveCoverTextLayerText(layer, generatedTitle)).trim() || '空文字'
          return (
            <div
              key={layer.id}
              draggable={!controlsDisabled && !layer.locked}
              onDragStart={(event) => event.dataTransfer.setData('text/cover-layer-id', layer.id)}
              onDragOver={(event) => event.preventDefault()}
              onDrop={(event) => handleDrop(layer.id, event.dataTransfer.getData('text/cover-layer-id'))}
              onClick={() => onSelectedLayerIdChange(layer.id)}
              className={`flex min-w-0 cursor-pointer items-center gap-1.5 rounded-xl border px-2 py-2 transition ${active
                ? 'border-violet-300 bg-violet-50 shadow-[0_6px_18px_rgba(139,92,246,0.10)]'
                : 'border-slate-200 bg-white hover:border-violet-200 hover:bg-violet-50/40'}`}
            >
              <GripVertical size={13} className={layer.locked ? 'text-slate-200' : 'shrink-0 cursor-grab text-slate-300'} />
              <div className="min-w-0 flex-1">
                <div className={`truncate text-[11px] font-black ${layer.visible ? 'text-slate-700' : 'text-slate-400 line-through'}`}>{text}</div>
                <div className="mt-0.5 flex items-center gap-1.5">
                  <span className={`rounded px-1 py-0.5 text-[9px] font-black ${layer.role === 'primary' ? 'bg-violet-100 text-violet-600' : 'bg-slate-100 text-slate-500'}`}>
                    {layer.role === 'primary' && layer.content.type === 'binding' ? '自动标题' : layer.role === 'primary' ? '主标题' : '固定文字'}
                  </span>
                  <span className="truncate text-[9px] font-medium text-slate-400">{layer.name}</span>
                </div>
              </div>
              <button
                type="button"
                title={layer.visible ? '隐藏图层' : '显示图层'}
                disabled={controlsDisabled}
                onClick={(event) => {
                  event.stopPropagation()
                  commit(updateCoverTextLayer(layout, layer.id, (current) => ({ ...current, visible: !current.visible })), layer.id)
                }}
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-white hover:text-violet-600 disabled:opacity-40"
              >
                {layer.visible ? <Eye size={13} /> : <EyeOff size={13} />}
              </button>
              <button
                type="button"
                title={layer.locked ? '解锁图层' : '锁定图层'}
                disabled={controlsDisabled}
                onClick={(event) => {
                  event.stopPropagation()
                  commit(updateCoverTextLayer(layout, layer.id, (current) => ({ ...current, locked: !current.locked })), layer.id)
                }}
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-white hover:text-violet-600 disabled:opacity-40"
              >
                {layer.locked ? <Lock size={13} /> : <Unlock size={13} />}
              </button>
            </div>
          )
        }) : (
          <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 px-3 py-4 text-center">
            <div className="text-[11px] font-bold text-slate-500">当前没有文字图层</div>
            <button type="button" disabled={controlsDisabled} onClick={handleRestorePrimary} className="mt-2 inline-flex items-center gap-1 text-[11px] font-black text-violet-600 disabled:opacity-50">
              <RotateCw size={11} />恢复项目标题
            </button>
          </div>
        )}
      </div>

      {layout.layers.length > 0 && !hasPrimary ? (
        <button
          type="button"
          disabled={controlsDisabled || layout.layers.length >= MAX_COVER_TEXT_LAYERS}
          onClick={handleRestorePrimary}
          className="mt-2 inline-flex items-center gap-1 text-[10px] font-black text-violet-600 hover:text-violet-700 disabled:opacity-50"
        >
          <RotateCw size={10} />恢复项目标题
        </button>
      ) : null}

      {selected ? (
        <div className={`mt-3 ${controlsDisabled ? 'pointer-events-none opacity-50' : ''}`}>
          <div className="mb-2 flex items-center gap-1.5">
            <button type="button" title="置于顶层" disabled={selected.locked || selectedIndex === layout.layers.length - 1} onClick={() => moveSelected('top')} className={iconButtonClass(selected.locked || selectedIndex === layout.layers.length - 1)}><ChevronsUp size={12} /></button>
            <button type="button" title="上移一层" disabled={selected.locked || selectedIndex === layout.layers.length - 1} onClick={() => moveSelected('up')} className={iconButtonClass(selected.locked || selectedIndex === layout.layers.length - 1)}><ArrowUp size={12} /></button>
            <button type="button" title="下移一层" disabled={selected.locked || selectedIndex <= 0} onClick={() => moveSelected('down')} className={iconButtonClass(selected.locked || selectedIndex <= 0)}><ArrowDown size={12} /></button>
            <button type="button" title="置于底层" disabled={selected.locked || selectedIndex <= 0} onClick={() => moveSelected('bottom')} className={iconButtonClass(selected.locked || selectedIndex <= 0)}><ChevronsDown size={12} /></button>
            <div className="flex-1" />
            <button type="button" title="复制图层" disabled={selected.locked || literalTextBudgetExhausted || layout.layers.length >= MAX_COVER_TEXT_LAYERS} onClick={handleDuplicate} className={iconButtonClass(selected.locked || literalTextBudgetExhausted || layout.layers.length >= MAX_COVER_TEXT_LAYERS)}><Copy size={12} /></button>
            <button type="button" title="删除图层" disabled={selected.locked} onClick={() => setDeleteTarget(selected)} className={iconButtonClass(selected.locked)}><Trash2 size={12} /></button>
          </div>

          <label className="block text-[11px] font-black text-slate-600">当前文字内容</label>
          <textarea
            value={selectedTextValue}
            disabled={selected.locked}
            maxLength={selectedTextLimit}
            rows={2}
            onChange={(event) => {
              const nextText = event.target.value.slice(0, selectedTextLimit)
              if (selected.role === 'primary') {
                onPrimaryTitleTextChange?.(nextText)
                return
              }
              updateSelected((layer) => ({
                ...layer,
                content: { type: 'literal', text: nextText },
                name: nextText.trim().slice(0, 20) || layer.name,
              }))
            }}
            className="mt-1.5 w-full resize-none rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[13px] font-bold text-slate-800 outline-none transition focus:border-violet-400 focus:bg-white focus:ring-2 focus:ring-violet-500/10 disabled:cursor-not-allowed disabled:opacity-60"
          />
          <div className="mt-1 text-right text-[9px] font-bold text-slate-400">
            {Math.min(selectedTextValue.length, selectedTextLimit)}/{selectedTextLimit}
          </div>
          {selected.role === 'primary' && primaryTitleText ? (
            <button
              type="button"
              disabled={selected.locked}
              onClick={() => onPrimaryTitleTextChange?.('')}
              className="mt-1.5 inline-flex items-center gap-1 text-[10px] font-black text-violet-600 hover:text-violet-700 disabled:opacity-50"
            >
              <RotateCw size={10} />恢复使用项目自动标题
            </button>
          ) : selected.role === 'primary' ? (
            <p className="mt-1.5 text-[10px] font-medium text-slate-400">当前绑定项目生成标题；这里修改的是本项目的标题覆盖内容。</p>
          ) : null}
        </div>
      ) : null}

      <ConfirmDialogB
        open={Boolean(deleteTarget)}
        title="删除文字图层？"
        description={deleteTarget ? `将删除「${deleteTarget.name}」，其内容和样式将无法恢复。` : ''}
        confirmLabel="删除图层"
        tone="danger"
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (!deleteTarget) return
          const next = removeCoverTextLayer(layout, deleteTarget.id)
          const nextSelected = next.layers[Math.min(next.layers.length - 1, Math.max(0, layout.layers.findIndex((layer) => layer.id === deleteTarget.id) - 1))]?.id || null
          setDeleteTarget(null)
          commit(next, nextSelected)
        }}
      />
    </section>
  )
}
