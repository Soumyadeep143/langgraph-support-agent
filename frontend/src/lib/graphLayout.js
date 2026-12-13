// Positions and edge paths for the workflow canvas.
//
// The canvas is a fixed 1080x660 coordinate space. Nodes are placed on a
// left-to-right spine; anything the API reports that this file does not know
// about still gets a slot, so the picture never drops a node the graph has.
// Edges into the terminal node are routed along a bus under the graph, because
// those are the graph's "short paths" (policy says no, customer gets an answer)
// and drawing them straight would cut through the gate.

export const CANVAS = { width: 1080, height: 600 }
const BUS_Y = 548

const POSITIONS = {
  ingest: [90, 300],
  triage: [270, 300],
  order_lookup: [450, 150],
  kb_search: [450, 300],
  escalate: [450, 450],
  policy_check: [630, 150],
  pending_notice: [630, 300],
  approval_gate: [810, 300],
  execute_action: [990, 300],
  draft_response: [990, 460],
}

const FALLBACK_START = [110, 540]

export function layoutGraph(spec) {
  if (!spec?.nodes?.length) return { nodes: [], edges: [], canvas: CANVAS }

  const placed = new Map()
  let extra = 0
  const nodes = spec.nodes.map((node) => {
    let point = POSITIONS[node.id]
    if (!point) {
      point = [FALLBACK_START[0] + extra * 150, FALLBACK_START[1]]
      extra += 1
    }
    placed.set(node.id, point)
    return {
      ...node,
      x: point[0],
      y: point[1],
      xPct: (point[0] / CANVAS.width) * 100,
      yPct: (point[1] / CANVAS.height) * 100,
    }
  })

  const edges = (spec.edges || [])
    .filter((edge) => placed.has(edge.source) && placed.has(edge.target))
    .map((edge) => {
      const [sx, sy] = placed.get(edge.source)
      const [tx, ty] = placed.get(edge.target)
      const bus = edge.target === spec.terminal && edge.source !== 'execute_action'
      return {
        ...edge,
        d: bus ? busPath(sx, sy, tx, ty) : directPath(sx, sy, tx, ty),
        bus,
      }
    })

  return { nodes, edges, canvas: CANVAS }
}

function directPath(sx, sy, tx, ty) {
  if (Math.abs(sx - tx) < 1) {
    // vertical: leave from the bottom, arrive at the top
    return `M ${sx} ${sy} C ${sx} ${sy + 40} ${tx} ${ty - 40} ${tx} ${ty}`
  }
  if (Math.abs(sy - ty) < 1) {
    // horizontal
    return `M ${sx} ${sy} C ${sx + 60} ${sy} ${tx - 60} ${ty} ${tx} ${ty}`
  }
  const midX = (sx + tx) / 2
  return `M ${sx} ${sy} C ${midX} ${sy} ${midX} ${ty} ${tx} ${ty}`
}

function busPath(sx, sy, tx, ty) {
  const drop = Math.max(sy + 46, 60)
  return [
    `M ${sx} ${sy}`,
    `C ${sx} ${drop} ${sx + 30} ${BUS_Y} ${sx + 90} ${BUS_Y}`,
    `L ${tx - 60} ${BUS_Y}`,
    `C ${tx - 18} ${BUS_Y} ${tx} ${ty + 60} ${tx} ${ty + 26}`,
  ].join(' ')
}

/** Which edges belong to a run, given the nodes it visited in order. */
export function activeEdges(edges, sequence) {
  const set = new Set()
  for (let index = 0; index < sequence.length - 1; index += 1) {
    set.add(`${sequence[index]}->${sequence[index + 1]}`)
  }
  return set
}
