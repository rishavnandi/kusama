export function LineageFigure() {
  return (
    <div
      className="lineage-figure"
      role="img"
      aria-label="Data and agent inputs create an auditable run that produces a model"
    >
      <svg viewBox="0 0 720 360" aria-hidden="true">
        <g className="lineage-paths">
          <path d="M170 90 H250 Q270 90 280 110 L330 180" />
          <path d="M550 90 H470 Q450 90 440 110 L390 180" />
          <path d="M360 220 V270" />
        </g>
        <g className="lineage-node-svg">
          <rect x="40" y="60" width="130" height="60" />
          <text x="105" y="96">
            DATA
          </text>
        </g>
        <g className="lineage-node-svg">
          <rect x="550" y="60" width="130" height="60" />
          <text x="615" y="96">
            AGENT
          </text>
        </g>
        <g className="lineage-node-svg lineage-node-active">
          <rect x="295" y="160" width="130" height="60" />
          <text x="360" y="196">
            RUN
          </text>
        </g>
        <g className="lineage-node-svg">
          <rect x="295" y="270" width="130" height="60" />
          <text x="360" y="306">
            MODEL
          </text>
        </g>
      </svg>
    </div>
  )
}
