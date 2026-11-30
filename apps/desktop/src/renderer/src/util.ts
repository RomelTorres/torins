/** An error from the main process or the core, without Electron's "Error invoking remote method" wrapper. */
export const clean = (e: unknown): string =>
  String((e as Error)?.message ?? e).replace(/^Error invoking remote method '[^']+': (Error: )?/, "");
