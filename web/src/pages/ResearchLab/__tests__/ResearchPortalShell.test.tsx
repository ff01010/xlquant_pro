import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import ResearchPortalShell from '../ResearchPortalShell';

vi.mock('../ResearchLabPage', () => ({
  default: () => <div>研究中心内容</div>,
}));

vi.mock('../researchSession', () => ({
  exitResearchSession: vi.fn(),
}));

describe('ResearchPortalShell', () => {
  it('provides an independent vertical scroll area inside the fixed viewport', () => {
    const { container } = render(
      <ResearchPortalShell
        session={{
          userId: 'research-user',
          role: 'admin',
          source: 'local',
          returnUrl: 'http://localhost:28601',
        }}
      />,
    );

    expect(container.firstElementChild).toHaveClass(
      'flex',
      'h-screen',
      'flex-col',
      'overflow-hidden',
    );
    expect(screen.getByRole('banner')).toHaveClass('shrink-0');
    expect(screen.getByRole('main')).toHaveClass(
      'min-h-0',
      'flex-1',
      'overflow-y-auto',
    );
  });
});
