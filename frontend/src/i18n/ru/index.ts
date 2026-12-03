import { common } from "./common";
import { gateway } from "./gateway";
import { home } from "./home";
import { nodes } from "./nodes";
import { shell } from "./shell";
import { system } from "./system";
import { tunnel } from "./tunnel";

// One file per area so the areas can be translated independently; a key shared by two areas must read the same.
export const RU: Record<string, string> = { ...common, ...shell, ...home, ...nodes, ...tunnel, ...gateway, ...system };
