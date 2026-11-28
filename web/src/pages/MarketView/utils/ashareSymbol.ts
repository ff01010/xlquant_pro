export const DEFAULT_A_SHARE_SYMBOL = '688449.SH';

const A_SHARE_SYMBOL_PATTERN = /^\d{6}\.(?:SH|SZ|BJ)$/;

export function normalizeAshareSymbol(value: string | null | undefined): string | null {
  const normalized = (value || '').trim().toUpperCase().replace(/\.SS$/, '.SH');
  return A_SHARE_SYMBOL_PATTERN.test(normalized) ? normalized : null;
}

export function resolveAshareSymbol(value: string | null | undefined): string {
  return normalizeAshareSymbol(value) || DEFAULT_A_SHARE_SYMBOL;
}
