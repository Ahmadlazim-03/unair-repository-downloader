/** Bridge to the native desktop shell, absent when running in a plain browser. */
type Bridge = {
  open_approval: (url: string, username?: string, password?: string) => Promise<boolean>;
  close_approval: () => Promise<boolean>;
  reveal: (path: string) => Promise<boolean>;
};

declare global {
  interface Window { pywebview?: { api: Bridge } }
}

export const desktop = () => window.pywebview?.api;

/** Show the eduVPN approval page: an app window when possible, a tab otherwise. */
export async function openApproval(url: string, username = '', password = '') {
  const shell = desktop();
  if (shell) { await shell.open_approval(url, username, password); return 'window'; }
  window.open(url, 'eduvpn-approval', 'width=560,height=720');
  return 'tab';
}

export async function closeApproval() {
  const shell = desktop();
  if (shell) { try { await shell.close_approval(); } catch { /* already gone */ } }
}

/** Show a saved file in the system file manager. Only the desktop shell can. */
export async function revealFile(path: string) {
  const shell = desktop();
  if (!shell) return false;
  try { return await shell.reveal(path); } catch { return false; }
}
