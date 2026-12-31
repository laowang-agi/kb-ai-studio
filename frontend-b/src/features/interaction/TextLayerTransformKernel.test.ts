import { describe, expect, it } from 'vitest'

import {
  clampTextLayerDrag,
  getLineWidthControlOffsets,
  getTextLayerTargetStyle,
} from './TextLayerTransformKernel'

describe('TextLayerTransformKernel geometry', () => {
  it('maps the iframe DOM box without adding a CSS scale transform', () => {
    const style = getTextLayerTargetStyle({
      x: 200,
      y: 300,
      width: 400,
      height: 100,
      anchorX: 540,
      anchorY: 960,
      layoutWidth: 400,
      layoutHeight: 100,
      xShiftPercent: -50,
      yShiftPercent: -100,
      angle: 15,
    }, 1080, 1920)

    expect(style.left).toBe('50%')
    expect(style.top).toBe('50%')
    expect(style.width).toBe(`${400 / 1080 * 100}%`)
    expect(style.transform).toBe('translate(-50%, -100%) rotate(15deg)')
    expect(String(style.transform)).not.toContain('scale')
  })

  it('keeps the rotated true-render bounds inside the composition', () => {
    expect(clampTextLayerDrag(
      { x: 900, y: 1800, width: 160, height: 100 },
      80,
      80,
      1080,
      1920,
    )).toEqual({ dx: 20, dy: 20 })

    expect(clampTextLayerDrag(
      { x: 10, y: 20, width: 160, height: 100 },
      -40,
      -50,
      1080,
      1920,
    )).toEqual({ dx: -10, dy: -20 })
  })

  it('places side handles on the independent line-width edges', () => {
    const centered = getLineWidthControlOffsets(
      { layoutWidth: 400, anchorX: 540, xShiftPercent: -50, angle: 0 },
      216,
      1080,
    )
    expect(centered.lineWidth).toBe(648)
    expect(centered.west).toEqual({ x: -124, y: -0 })
    expect(centered.east).toEqual({ x: 124, y: 0 })

    const left = getLineWidthControlOffsets(
      { layoutWidth: 400, anchorX: 216, xShiftPercent: 0, angle: 0 },
      216,
      1080,
    )
    expect(left.west).toEqual({ x: 0, y: 0 })
    expect(left.east).toEqual({ x: 248, y: 0 })

    const paddedWiderThanLineBox = getLineWidthControlOffsets(
      { layoutWidth: 688, anchorX: 540, xShiftPercent: -50, angle: 0 },
      216,
      1080,
    )
    expect(paddedWiderThanLineBox.west).toEqual({ x: 20, y: 0 })
    expect(paddedWiderThanLineBox.east).toEqual({ x: -20, y: -0 })

    const rotated = getLineWidthControlOffsets(
      { layoutWidth: 400, anchorX: 540, xShiftPercent: -50, angle: 90 },
      216,
      1080,
    )
    expect(rotated.west.x).toBeCloseTo(0, 8)
    expect(rotated.west.y).toBe(-124)
    expect(rotated.east.x).toBeCloseTo(0, 8)
    expect(rotated.east.y).toBe(124)

    const offsetCaption = getLineWidthControlOffsets(
      { layoutWidth: 300, anchorX: 600, xShiftPercent: -50, angle: 0 },
      60,
      1080,
      1080,
      'caption',
    )
    expect(offsetCaption.lineWidth).toBe(840)
    expect(offsetCaption.west.x).toBe(-270)
    expect(offsetCaption.east.x).toBe(270)
  })
})
