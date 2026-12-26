import type { ReactNode } from 'react';
import 'antd/dist/reset.css';
import './style.css';
import EvidenceProvider from '../components/shared/EvidenceProvider';

export const metadata = { title: 'TestForge', description: 'Local test-generation evidence' };
export default function Layout({children}: {children: ReactNode}) {
  return <html lang="en"><body><EvidenceProvider>{children}</EvidenceProvider></body></html>;
}
