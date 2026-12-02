// The few texts the main process shows itself (the window menu, file dialogs), in the app's
// language; the rest of the app's texts are in the renderer's strings tables.
import { app } from "electron";

const en = {
  file: "File",
  newHouse: "New House…",
  addExisting: "Add an Existing House…",
  allHouses: "All Houses",
  share: "Share…",
  edit: "Edit",
  undo: "Undo",
  redo: "Redo",
  view: "View",
  drawings: "Drawings",
  sources: "Sources",
  sidePanel: "Side Panel",
  details: "Details (ids, exact changes, timings)",
  help: "Help",
  howItWorks: "How Torins Works",
  addHouseFolder: "Add a house that is somewhere else",
  fromModel: "Make a house from a model file",
  houseModel: "House model",
  shareTitle: "Share this house as one file",
  house: "House",
  drawingsPdf: "Export drawings as PDF",
  drawingsFile: "drawings",
  svgFolder: "Folder for the SVG drawings",
  export3d: "Export the 3D model",
  exportModel: "Export the house model",
  libraryFolder: "Where your houses are kept",
  addSources: "Add plans and photos of the house",
  plansPhotos: "Plans and photos",
};
type Key = keyof typeof en;

const de: Record<Key, string> = {
  file: "Datei",
  newHouse: "Neues Haus…",
  addExisting: "Vorhandenes Haus hinzufügen…",
  allHouses: "Alle Häuser",
  share: "Teilen…",
  edit: "Bearbeiten",
  undo: "Rückgängig",
  redo: "Wiederholen",
  view: "Ansicht",
  drawings: "Zeichnungen",
  sources: "Quellen",
  sidePanel: "Seitenleiste",
  details: "Details (IDs, genaue Änderungen, Zeiten)",
  help: "Hilfe",
  howItWorks: "So funktioniert Torins",
  addHouseFolder: "Ein Haus hinzufügen, das woanders liegt",
  fromModel: "Haus aus einer Modelldatei machen",
  houseModel: "Hausmodell",
  shareTitle: "Dieses Haus als eine Datei teilen",
  house: "Haus",
  drawingsPdf: "Zeichnungen als PDF exportieren",
  drawingsFile: "Zeichnungen",
  svgFolder: "Ordner für die SVG-Zeichnungen",
  export3d: "3D-Modell exportieren",
  exportModel: "Hausmodell exportieren",
  libraryFolder: "Wo deine Häuser liegen",
  addSources: "Pläne und Fotos des Hauses hinzufügen",
  plansPhotos: "Pläne und Fotos",
};

const es: Record<Key, string> = {
  file: "Archivo",
  newHouse: "Casa nueva…",
  addExisting: "Añadir una casa existente…",
  allHouses: "Todas las casas",
  share: "Compartir…",
  edit: "Edición",
  undo: "Deshacer",
  redo: "Rehacer",
  view: "Ver",
  drawings: "Dibujos",
  sources: "Fuentes",
  sidePanel: "Panel lateral",
  details: "Detalles (ids, cambios exactos, tiempos)",
  help: "Ayuda",
  howItWorks: "Cómo funciona Torins",
  addHouseFolder: "Añadir una casa que está en otro lugar",
  fromModel: "Crear una casa a partir de un modelo",
  houseModel: "Modelo de casa",
  shareTitle: "Compartir esta casa en un solo archivo",
  house: "Casa",
  drawingsPdf: "Exportar los dibujos como PDF",
  drawingsFile: "dibujos",
  svgFolder: "Carpeta para los dibujos SVG",
  export3d: "Exportar el modelo 3D",
  exportModel: "Exportar el modelo de la casa",
  libraryFolder: "Dónde se guardan tus casas",
  addSources: "Añadir planos y fotos de la casa",
  plansPhotos: "Planos y fotos",
};

const tables = { en, de, es } as const;

/** The language for a setting: "system" follows the system's language when Torins speaks it. */
export function resolveLanguage(setting: string | undefined): keyof typeof tables {
  if (setting && setting in tables) return setting as keyof typeof tables;
  const sys = app.getLocale().slice(0, 2).toLowerCase();
  return sys in tables ? (sys as keyof typeof tables) : "en";
}

let current: keyof typeof tables = "en";
export function setTextLanguage(setting: string | undefined): void {
  current = resolveLanguage(setting);
}

export function mt(key: Key): string {
  return tables[current][key];
}
