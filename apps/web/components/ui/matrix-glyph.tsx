import type { ComponentType, SVGProps } from "react"
import { ArrowRight } from "pixelarticons/react/ArrowRight"
import { Box } from "pixelarticons/react/Box"
import { Chart } from "pixelarticons/react/Chart"
import { Check } from "pixelarticons/react/Check"
import { Clock } from "pixelarticons/react/Clock"
import { Database } from "pixelarticons/react/Database"
import { Folder } from "pixelarticons/react/Folder"
import { GitBranch } from "pixelarticons/react/GitBranch"
import { Home } from "pixelarticons/react/Home"
import { Link } from "pixelarticons/react/Link"
import { Logout } from "pixelarticons/react/Logout"
import { Menu } from "pixelarticons/react/Menu"
import { Play } from "pixelarticons/react/Play"
import { Plus } from "pixelarticons/react/Plus"
import { Robot } from "pixelarticons/react/Robot"
import { Save } from "pixelarticons/react/Save"
import { Search } from "pixelarticons/react/Search"
import { Send } from "pixelarticons/react/Send"
import { Server } from "pixelarticons/react/Server"
import { Settings2 } from "pixelarticons/react/Settings2"
import { Sparkle } from "pixelarticons/react/Sparkle"
import { Terminal } from "pixelarticons/react/Terminal"
import { TestTube } from "pixelarticons/react/TestTube"
import { Trash } from "pixelarticons/react/Trash"
import { Upload } from "pixelarticons/react/Upload"

import { cn } from "@/lib/utils"

const glyphs = {
  home: Home,
  overview: Chart,
  database: Database,
  project: Folder,
  inspect: Search,
  agent: Robot,
  experiment: TestTube,
  model: Box,
  deploy: Server,
  branch: GitBranch,
  settings: Settings2,
  history: Clock,
  check: Check,
  trace: Terminal,
  runs: Play,
  connections: Link,
  menu: Menu,
  logout: Logout,
  play: Play,
  upload: Upload,
  add: Plus,
  save: Save,
  send: Send,
  arrow: ArrowRight,
  sparkle: Sparkle,
  delete: Trash,
} satisfies Record<string, ComponentType<SVGProps<SVGSVGElement>>>

export type MatrixGlyphName = keyof typeof glyphs

export function MatrixGlyph({
  name,
  size = 24,
  animated = false,
  label,
  className,
}: {
  name: MatrixGlyphName
  size?: number
  animated?: boolean
  label?: string
  className?: string
}) {
  const Icon = glyphs[name]

  return (
    <Icon
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      width={size}
      height={size}
      className={cn(
        "matrix-glyph",
        animated && "matrix-glyph-active",
        className
      )}
    />
  )
}
