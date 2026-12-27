import { describe, expect, it } from 'vitest';
import { renderAuthPage, renderLandingPage, renderPrivacyPage, renderStoryPage } from './publicPages';

describe('shell/publicPages', () => {
  it('renders the landing page with hero, features, stats, FAQs, header, and footer', () => {
    const page = renderLandingPage();
    expect(page.querySelector('header')).not.toBeNull();
    expect(page.querySelector('footer')).not.toBeNull();
    expect(page.textContent).toContain('Use it on your own.');
    expect(page.textContent).toContain('One place for the whole sale.');
    expect(page.textContent).toContain('Always free');
    const faqs = page.querySelectorAll('details.kw-accordion');
    expect(faqs.length).toBe(5);
    expect(faqs[0]?.hasAttribute('open')).toBe(true);
    expect(page.querySelector('a[href="/account/settings"]')).not.toBeNull();
    expect(page.querySelectorAll('.kw-feature-zig--reverse').length).toBe(2);
  });

  it('renders the privacy page with data deletion instructions', () => {
    const page = renderPrivacyPage();
    expect(page.querySelector('h1')?.textContent).toBe('Privacy Policy');
    expect(page.textContent).toContain('Your Data Deletion Rights');
    expect(page.textContent).toContain('privacy@kernelworx.app');
    expect(page.querySelector('header a[href="/#how-it-works"]')).not.toBeNull();
  });

  it('renders the story page', () => {
    const page = renderStoryPage();
    expect(page.querySelector('h1')?.textContent).toBe('The Story of KernelWorx');
    expect(page.textContent).toContain('Sponsor KernelWorx');
  });

  it('renders auth pages with kw-auth-form custom element', () => {
    const login = renderAuthPage('login');
    expect(login.querySelector('kw-auth-form')?.getAttribute('data-mode')).toBe('login');
    expect(login.querySelector('.kw-auth-card--wide')).toBeNull();

    const signup = renderAuthPage('signup');
    expect(signup.querySelector('kw-auth-form')?.getAttribute('data-mode')).toBe('signup');
    expect(signup.querySelector('.kw-auth-card--wide')).not.toBeNull();

    const forgot = renderAuthPage('forgot-password');
    expect(forgot.querySelector('kw-auth-form')?.getAttribute('data-mode')).toBe('forgot-password');
  });
});
