import { useState } from 'react';
import { LogOut, UserPlus } from 'lucide-react';
import { setActiveAccount } from '../lib/account-storage';
import { apiFetch } from '../lib/api';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from './ui/dialog';

interface AccountModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  email: string | null;
  needsServer: boolean;
  onGoogle: () => void;
  onOpenSettings: () => void;
}

export function AccountModal({ open, onOpenChange, email, needsServer, onGoogle, onOpenSettings }: AccountModalProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const signOut = async () => {
    setBusy(true);
    setError('');
    try {
      const response = await apiFetch('/api/auth/logout', { method: 'POST', credentials: 'include' });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      setActiveAccount(null);
      window.location.reload();
    } catch {
      setError('Could not sign out. Check the connection and try again.');
      setBusy(false);
    }
  };

  const action = 'flex min-h-11 w-full items-center justify-center gap-2 rounded-lg border px-4 text-sm font-medium cursor-pointer disabled:opacity-50';

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{email ? 'Your account' : 'Sign in'}</DialogTitle>
          <DialogDescription>
            {needsServer
              ? 'Enter your Jarvis server address first.'
              : 'Google will let you choose an account or add a new one.'}
          </DialogDescription>
        </DialogHeader>
        {email && <div className="truncate rounded-lg border p-3">{email}</div>}
        {needsServer ? (
          <button type="button" className={action} onClick={onOpenSettings}>Open Settings</button>
        ) : (
          <button type="button" className={action} disabled={busy} onClick={() => { onOpenChange(false); onGoogle(); }}>
            <UserPlus size={16} />
            {email ? 'Switch or add account' : 'Continue with Google'}
          </button>
        )}
        {email && (
          <button type="button" className={action} disabled={busy} onClick={() => void signOut()}>
            <LogOut size={16} />
            Sign out
          </button>
        )}
        {error && <p role="alert" style={{ color: 'var(--color-error)' }}>{error}</p>}
      </DialogContent>
    </Dialog>
  );
}
