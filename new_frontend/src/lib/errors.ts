import axios from 'axios';

type ValidationItem = { loc?: (string | number)[]; msg?: string };

function describeValidationItem(item: ValidationItem): string {
  const field = (item.loc ?? []).filter(p => p !== 'body' && p !== 'query' && p !== 'path').join('.');
  const msg = item.msg ?? 'is invalid';
  return field ? `${field}: ${msg}` : msg;
}

/**
 * Turn anything thrown by an API call into a sentence that is safe to render.
 * FastAPI sends `detail` as a string for HTTPException and as an array of
 * objects for 422 validation errors; rendering the array directly crashes React.
 */
export function getErrorMessage(err: unknown, fallback = 'Something went wrong. Please try again.'): string {
  if (axios.isAxiosError(err)) {
    const detail = (err.response?.data as { detail?: unknown } | undefined)?.detail;
    // The server's catch-all says nothing useful; the fallback names what failed.
    if (detail === 'Internal server error') return fallback;
    if (typeof detail === 'string' && detail.trim()) return detail;
    if (Array.isArray(detail) && detail.length) {
      return detail.map(d => (typeof d === 'string' ? d : describeValidationItem(d as ValidationItem))).join('; ');
    }
    if (detail && typeof detail === 'object' && 'msg' in detail) {
      return describeValidationItem(detail as ValidationItem);
    }
    if (err.code === 'ECONNABORTED') return 'The request took too long. Please try again.';
    if (!err.response) return 'Could not reach the server. Check your connection and try again.';
    return fallback;
  }
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === 'string' && err) return err;
  return fallback;
}
