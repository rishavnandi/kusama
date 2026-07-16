"use client"

import { createContext, useContext } from "react"

import type { ProjectCatalog } from "@/lib/project-context"

const ProjectCatalogContext = createContext<ProjectCatalog | null>(null)

export function ProjectCatalogProvider({
  catalog,
  children,
}: {
  catalog: ProjectCatalog | null
  children: React.ReactNode
}) {
  return (
    <ProjectCatalogContext.Provider value={catalog}>
      {children}
    </ProjectCatalogContext.Provider>
  )
}

export function useProjectCatalog() {
  return useContext(ProjectCatalogContext)
}
