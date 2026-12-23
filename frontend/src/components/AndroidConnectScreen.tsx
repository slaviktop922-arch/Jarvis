import { useState, type FormEvent } from 'react';
import { useAppStore } from '../lib/store';

interface AndroidConnectScreenProps {
  onContinueOffline: () => void;
}

export function AndroidConnectScreen({ onContinueOffline }: AndroidConnectScreenProps) {
  const updateSettings = useAppStore((state) => state.updateSettings);
  const setModels = useAppStore((state) => state.setModels);
  const [apiUrl, setApiUrl] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [error, setError] = useState('');
  const [connecting, setConnecting] = useState(false);

  // Google sign-in needs only the server address: OAuth runs on the server and
  // MainActivity opens it in the system browser.
  const signInWithGoogle = async () => {
    const normalized = apiUrl.trim().replace(/\/+$/, '');
    let protocol = '';
    try {
      protocol = new URL(normalized).protocol;
    } catch { /* reported below */ }
    if (protocol !== 'http:' && protocol !== 'https:') {
      setError('Enter your server address above (https://...), then tap Sign in with Google.');
      return;
    }

    setConnecting(true);
    setError('');
    try {
      const response = await fetch(`${normalized}/api/auth/session`, {
        cache: 'no-store',
        signal: AbortSignal.timeout(60_000),
      });
      const session = response.ok ? await response.json() as { enabled?: boolean } : null;
      if (!session?.enabled) {
        setError('Google sign-in is not enabled on this server.');
        return;
      }
      updateSettings({ apiUrl: normalized, apiKey: apiKey.trim(), theme: 'dark' });
      window.location.assign(`${normalized}/api/auth/google/start?client=android`);
    } catch {
      setError('Cannot reach the server. Check the address and your connection.');
    } finally {
      setConnecting(false);
    }
  };

  const connect = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const normalized = apiUrl.trim().replace(/\/+$/, '');
    try {
      const parsed = new URL(normalized);
      if (!['http:', 'https:'].includes(parsed.protocol)) throw new Error('Unsupported protocol');

      setConnecting(true);
      setError('');
      const headers: Record<string, string> = {};
      const key = apiKey.trim();
      if (key) headers.Authorization = `Bearer ${key}`;

      const health = await fetch(`${normalized}/health`, {
        headers,
        signal: AbortSignal.timeout(12_000),
      });
      if (!health.ok) {
        throw new Error(
          health.status === 401
            ? 'The server rejected the API key'
            : `Server health check failed (HTTP ${health.status})`,
        );
      }

      const modelsResponse = await fetch(`${normalized}/v1/models`, {
        headers,
        signal: AbortSignal.timeout(15_000),
      });
      if (modelsResponse.status === 401) {
        throw new Error('Enter the API key required by this server');
      }
      if (!modelsResponse.ok) {
        throw new Error(`Could not load models (HTTP ${modelsResponse.status})`);
      }

      const modelsData = await modelsResponse.json();
      const models = Array.isArray(modelsData?.data) ? modelsData.data : [];
      if (models.length === 0) {
        throw new Error('The server is reachable, but no chat models are available');
      }

      updateSettings({ apiUrl: normalized, apiKey: key, theme: 'dark' });
      setModels(models);
      setError('');
    } catch (caught) {
      if (caught instanceof Error) {
        if (caught.name === 'TimeoutError') {
          setError('Connection timed out. Check that the server is running and reachable from this phone.');
        } else if (caught instanceof TypeError) {
          setError('Cannot reach the server. Check the address, Wi-Fi network, and server CORS settings.');
        } else {
          setError(caught.message);
        }
      } else {
        setError('Enter a valid server URL, including http:// or https://');
      }
    } finally {
      setConnecting(false);
    }
  };

  return (
    <main className="min-h-full w-full flex items-center justify-center px-5 py-10" style={{ background: '#070b11', color: '#ededef' }}>
      <section className="w-full max-w-md rounded-3xl p-6 sm:p-8" style={{ background: '#101923', border: '1px solid rgba(34,211,238,.22)', boxShadow: '0 0 45px rgba(34,211,238,.08)' }}>
        <div className="text-center mb-7">
          <div className="mx-auto mb-4 grid place-items-center rounded-full w-20 h-20" style={{ border: '1px solid rgba(34,211,238,.55)', boxShadow: 'inset 0 0 24px rgba(34,211,238,.14), 0 0 28px rgba(34,211,238,.12)' }}>
            <span className="text-3xl font-semibold" style={{ color: '#67e8f9' }}>J</span>
          </div>
          <p className="text-xs tracking-[.35em] font-semibold" style={{ color: '#67e8f9' }}>PERSONAL AI SYSTEM</p>
          <h1 className="text-3xl font-semibold tracking-wider mt-2">Jarvis</h1>
          <p className="text-sm mt-3" style={{ color: '#9caab8' }}>Connect to your Jarvis server to start chatting.</p>
        </div>

        <form onSubmit={connect} className="space-y-4">
          <label className="block text-sm">
            <span className="block mb-2" style={{ color: '#c6d2dc' }}>Server API address</span>
            <input
              value={apiUrl}
              onChange={(event) => setApiUrl(event.target.value)}
              placeholder="https://your-server.example"
              autoCapitalize="none"
              autoCorrect="off"
              inputMode="url"
              className="w-full rounded-xl px-4 py-3 outline-none"
              style={{ background: '#09111a', border: '1px solid #263b4b', color: '#f4fbff' }}
            />
          </label>
          <label className="block text-sm">
            <span className="block mb-2" style={{ color: '#c6d2dc' }}>API key <span style={{ color: '#7c8c99' }}>(optional)</span></span>
            <input
              type="password"
              value={apiKey}
              onChange={(event) => setApiKey(event.target.value)}
              placeholder="Only if your server requires it"
              autoComplete="off"
              className="w-full rounded-xl px-4 py-3 outline-none"
              style={{ background: '#09111a', border: '1px solid #263b4b', color: '#f4fbff' }}
            />
          </label>
          {error && <p role="alert" className="text-sm" style={{ color: '#ff8b8b' }}>{error}</p>}
          <button type="submit" disabled={connecting} className="w-full rounded-xl py-3 font-semibold disabled:opacity-60" style={{ background: '#22d3ee', color: '#061017' }}>
            {connecting ? 'CHECKING SERVER...' : 'CONNECT JARVIZ'}
          </button>
          <button type="button" onClick={() => void signInWithGoogle()} disabled={connecting} className="w-full rounded-xl py-3 font-medium disabled:opacity-60" style={{ background: '#fff', border: '1px solid #dadce0', color: '#3c4043' }}>
            Sign in with Google
          </button>
        </form>

        <p className="text-xs leading-relaxed mt-5" style={{ color: '#81919f' }}>
          The APK is the Android client. The Jarvis AI server must be running on a computer or hosted server reachable from this phone. Use HTTPS for servers exposed to the internet.
        </p>
        <button type="button" onClick={onContinueOffline} className="w-full mt-4 py-2 text-sm" style={{ color: '#8da6b8' }}>
          Continue without connecting
        </button>
      </section>
    </main>
  );
}
