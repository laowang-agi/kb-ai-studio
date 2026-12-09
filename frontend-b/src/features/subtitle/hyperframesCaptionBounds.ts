export type HyperframesCaptionLayerBounds = {
  x: number
  y: number
  width: number
  height: number
  anchorX: number
  anchorY: number
  layoutWidth: number
  layoutHeight: number
  xShiftPercent: number
  yShiftPercent: number
  angle: number
}

export type HyperframesCaptionBounds = {
  main: HyperframesCaptionLayerBounds | null
  title: HyperframesCaptionLayerBounds | null
}
