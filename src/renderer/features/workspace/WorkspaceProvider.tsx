import { createContext, useContext, type ReactNode } from 'react';
import { ThemeProvider } from '../../theme/ThemeProvider';
import type { Workspace } from './types';
import { useKindleWorkspace } from './useKindleWorkspace';

const WorkspaceContext = createContext<Workspace | null>(null);

/** 组合业务状态与主题上下文；ToastProvider 需要位于外层。 */
export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const workspace = useKindleWorkspace();
  return (
    <WorkspaceContext.Provider value={workspace}>
      <ThemeProvider theme={workspace.form.theme} onThemeChange={workspace.setTheme}>
        {children}
      </ThemeProvider>
    </WorkspaceContext.Provider>
  );
}

export function useWorkspace(): Workspace {
  const context = useContext(WorkspaceContext);
  if (!context) {
    throw new Error('useWorkspace must be used within WorkspaceProvider');
  }
  return context;
}
