import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch } from '../../lib/api';
import { toast } from 'sonner';
import { Puzzle, Upload, RefreshCw, Trash2, CheckCircle2, AlertCircle, Loader2 } from 'lucide-react';

type InstalledSkill = { name: string; source?: string };
type InstallResult = { name: string; success: boolean; skipped?: boolean; scripts_imported?: boolean; warnings?: string[]; dangerous_capabilities?: string[] };

export function PluginsPage() {
  const inputRef = useRef<HTMLInputElement>(null);
  const [skills, setSkills] = useState<InstalledSkill[]>([]);
  const [loading, setLoading] = useState(true);
  const [installing, setInstalling] = useState(false);
  const [results, setResults] = useState<InstallResult[]>([]);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const response = await apiFetch('/v1/skills');
      if (!response.ok) throw new Error(`Could not load plugins (${response.status})`);
      const data = await response.json() as { skills?: InstalledSkill[] };
      setSkills(data.skills ?? []);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not load plugins');
    } finally { setLoading(false); }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  const install = async (file?: File) => {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.zip')) {
      toast.error('Выбери ZIP-архив плагина.');
      return;
    }
    setInstalling(true);
    setResults([]);
    try {
      const body = new FormData();
      body.append('file', file);
      const response = await apiFetch('/v1/skills/upload', { method: 'POST', body });
      const data = await response.json() as { detail?: string; installed?: number; total?: number; results?: InstallResult[] };
      if (!response.ok) throw new Error(data.detail || `Install failed (${response.status})`);
      setResults(data.results ?? []);
      if ((data.installed ?? 0) > 0) toast.success(`Установлено навыков: ${data.installed}`);
      else toast.warning('Не удалось установить навыки. Проверь результат ниже.');
      await refresh();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Ошибка установки плагина');
    } finally {
      setInstalling(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  };

  const remove = async (name: string) => {
    if (!window.confirm(`Удалить навык «${name}»?`)) return;
    try {
      const response = await apiFetch(`/v1/skills/${encodeURIComponent(name)}`, { method: 'DELETE' });
      const data = await response.json() as { detail?: string };
      if (!response.ok) throw new Error(data.detail || 'Не удалось удалить навык');
      toast.success(`Навык ${name} удалён`);
      await refresh();
    } catch (error) { toast.error(error instanceof Error ? error.message : 'Ошибка удаления'); }
  };

  return (
    <div className="h-full overflow-y-auto p-4 md:p-8">
      <div className="max-w-3xl mx-auto space-y-6">
        <div>
          <div className="flex items-center gap-3 mb-2"><Puzzle size={25} style={{ color: 'var(--color-accent)' }} /><h1 className="text-2xl font-semibold">Плагины и навыки</h1></div>
          <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>Устанавливай дополнительные возможности Jarvis из ZIP-файлов. Команды и терминал не нужны.</p>
        </div>

        <section className="rounded-2xl p-5 space-y-4" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
          <div className="flex items-center gap-2 font-medium"><Upload size={18} /> Установить плагин из ZIP</div>
          <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>Выбери ZIP-архив, содержащий один или несколько файлов SKILL.md. Jarvis проверит архив и установит найденные навыки вместе со скриптами.</p>
          <input ref={inputRef} type="file" accept=".zip,application/zip" disabled={installing} onChange={(event) => void install(event.target.files?.[0])} className="block w-full text-sm file:mr-3 file:rounded-lg file:border-0 file:px-4 file:py-2 file:font-medium file:cursor-pointer" />
          {installing && <div className="flex items-center gap-2 text-sm" style={{ color: 'var(--color-text-secondary)' }}><Loader2 className="animate-spin" size={16} /> Установка и проверка плагина…</div>}
        </section>

        {results.length > 0 && <section className="rounded-2xl p-5 space-y-3" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
          <h2 className="font-medium">Результат установки</h2>
          {results.map((item) => <div key={item.name} className="text-sm border-t pt-3" style={{ borderColor: 'var(--color-border)' }}>
            <div className="flex items-center gap-2">{item.success ? <CheckCircle2 size={16} style={{ color: 'var(--color-success)' }} /> : <AlertCircle size={16} style={{ color: 'var(--color-error)' }} />}<span className="font-medium">{item.name}</span><span className="ml-auto" style={{ color: 'var(--color-text-secondary)' }}>{item.skipped ? 'Уже установлен' : item.success ? 'Установлен' : 'Не установлен'}</span></div>
            {item.warnings?.map((warning, index) => <p key={index} className="mt-1 text-xs" style={{ color: 'var(--color-text-secondary)' }}>{warning}</p>)}
          </div>)}
        </section>}

        <section className="rounded-2xl p-5 space-y-3" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
          <div className="flex items-center justify-between"><h2 className="font-medium">Установленные навыки ({skills.length})</h2><button onClick={() => void refresh()} className="p-2 rounded-lg" title="Обновить"><RefreshCw size={16} /></button></div>
          {loading ? <div className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>Загрузка…</div> : skills.length === 0 ? <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>Пока нет установленных навыков.</p> : skills.map((skill) => <div key={`${skill.source}-${skill.name}`} className="flex items-center gap-3 py-2 border-t" style={{ borderColor: 'var(--color-border)' }}><Puzzle size={16} style={{ color: 'var(--color-accent)' }} /><div className="min-w-0 flex-1"><div className="text-sm font-medium truncate">{skill.name}</div><div className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>{skill.source || 'local'}</div></div>{skill.source === 'youtube-agent' && <button onClick={() => void remove(skill.name)} className="p-2 rounded-lg" title="Удалить навык"><Trash2 size={16} /></button>}</div>)}
        </section>
      </div>
    </div>
  );
}
