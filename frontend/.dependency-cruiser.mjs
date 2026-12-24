/** @type {import('dependency-cruiser').IConfiguration} */
export default {
  forbidden: [
    {
      name: "no-circular",
      severity: "error",
      comment: "Circular dependencies obscure ownership and break tree-shaking.",
      from: {
        path: "^src/",
        pathNot: "^src/routeTree\\.gen\\.ts$",
      },
      to: {
        circular: true,
      },
    },
    {
      name: "no-lib-importing-higher-layers",
      severity: "error",
      comment:
        "src/lib must stay at the bottom of the dependency graph and never import routes, features, components, or integrations.",
      from: {
        path: "^src/lib/",
      },
      to: {
        path: "^src/(routes|features|components|integrations)/",
      },
    },
    {
      name: "no-components-importing-routes-or-features",
      severity: "error",
      comment:
        "Shared UI components in src/components must stay decoupled from src/routes and src/features.",
      from: {
        path: "^src/components/",
      },
      to: {
        path: "^src/(routes|features)/",
      },
    },
    {
      name: "no-integrations-importing-routes-or-features",
      severity: "error",
      comment: "Framework integrations in src/integrations must not depend on routes or features.",
      from: {
        path: "^src/integrations/",
      },
      to: {
        path: "^src/(routes|features)/",
      },
    },
    {
      name: "no-server-only-in-components",
      severity: "error",
      comment:
        "UI components must not import server-only modules; call server functions or API clients instead.",
      from: {
        path: "^src/components/",
      },
      to: {
        path: "(^src/server/|\\.server\\.(ts|tsx)$)",
      },
    },
    {
      name: "no-node-builtins-in-ui",
      severity: "error",
      comment: "Browser UI layers (src/components, src/features) must not import Node built-ins.",
      from: {
        path: "^src/(components|features)/",
      },
      to: {
        dependencyTypes: ["core"],
      },
    },
  ],
  options: {
    exclude: {
      path: "^src/routeTree\\.gen\\.ts$",
    },
    doNotFollow: {
      path: "node_modules",
    },
    tsPreCompilationDeps: true,
    tsConfig: {
      fileName: "tsconfig.json",
    },
    combinedDependencies: true,
  },
};
