import { describe, expect, it } from 'vitest';
import { renderAuthPage, renderLandingPage, renderPrivacyPage, renderStoryPage } from './publicPages';

describe('shell/publicPages', () => {
  it('renders the landing page with hero, features, stats, FAQs, header, and footer', () => {
    const page = renderLandingPage();
    expect(page.querySelector('header nav')).toBeNull();
    expect(page.querySelector('header button[data-nav="/"]')).not.toBeNull();
    expect(page.querySelector('footer h6')?.textContent).toBe('KernelWorx');
    expect(page.querySelectorAll('footer h3').length).toBe(0);
    expect(page.querySelectorAll('footer .kw-footer-heading').length).toBe(3);
    expect(page.textContent).toContain('Use it on your own.');
    expect(page.textContent).toContain('One place for the whole sale.');
    expect(page.textContent).toContain('Always free');
    const statHeadings = Array.from(page.querySelectorAll('h2.kw-stats-value')).map((n) => n.textContent);
    expect(statHeadings).toEqual(['$0', '100%', '2 min']);
    expect(page.querySelectorAll('button[data-nav="/login"]').length).toBe(5);
    expect(page.querySelectorAll('.kw-card > .kw-card-content').length).toBe(6);
    expect(page.querySelector('a[href="/account/settings"]')).not.toBeNull();
    expect(page.querySelectorAll('.kw-feature-zig--reverse').length).toBe(2);
  });

  it('toggles landing FAQ accordions between expanded and collapsed states', () => {
    const page = renderLandingPage();
    const faqs = page.querySelectorAll('.kw-accordion');
    expect(faqs.length).toBe(5);
    const firstTrigger = faqs[0].querySelector('button.kw-accordion-trigger') as HTMLButtonElement;
    const secondTrigger = faqs[1].querySelector('button.kw-accordion-trigger') as HTMLButtonElement;
    const secondBody = faqs[1].querySelector('.kw-accordion-body') as HTMLElement;
    expect(firstTrigger.getAttribute('aria-expanded')).toBe('true');
    expect(secondTrigger.getAttribute('aria-expanded')).toBe('false');
    secondTrigger.click();
    expect(secondTrigger.getAttribute('aria-expanded')).toBe('true');
    expect(secondBody.hidden).toBe(false);
    secondTrigger.click();
    expect(secondTrigger.getAttribute('aria-expanded')).toBe('false');
    expect(secondBody.hidden).toBe(true);
  });

  it('renders the privacy page with data deletion instructions', () => {
    const page = renderPrivacyPage();
    expect(page.querySelector('h1')?.textContent).toBe('Privacy Policy');
    expect(page.querySelector('article.kw-card > .kw-card-content--lg')).not.toBeNull();
    expect(page.textContent).toContain('Your Data Deletion Rights');
    expect(page.textContent).toContain('privacy@kernelworx.app');
    expect(page.querySelector('header a[href="/#how-it-works"]')).not.toBeNull();
  });

  it('renders the story page', () => {
    const page = renderStoryPage();
    expect(page.querySelector('h1')?.textContent).toBe('The Story of KernelWorx');
    expect(page.querySelector('h6.kw-story-subtitle')).not.toBeNull();
    expect(page.querySelector('article.kw-card > .kw-story-card-content')).not.toBeNull();
    expect(page.textContent).toContain('Sponsor KernelWorx');
  });

  it('renders auth pages with kw-auth-form nested in kw-card-content and no main landmark', () => {
    const login = renderAuthPage('login');
    expect(login.tagName).toBe('DIV');
    expect(login.querySelector('main')).toBeNull();
    expect(login.querySelector('.kw-card > .kw-card-content--auth > kw-auth-form')?.getAttribute('data-mode')).toBe(
      'login',
    );
    expect(login.querySelector('.kw-auth-card--wide')).toBeNull();

    const signup = renderAuthPage('signup');
    expect(signup.classList.contains('kw-auth-page--signup')).toBe(true);
    expect(signup.querySelector('kw-auth-form')?.getAttribute('data-mode')).toBe('signup');
    expect(signup.querySelector('.kw-auth-card--wide')).not.toBeNull();

    const forgot = renderAuthPage('forgot-password');
    expect(forgot.querySelector('kw-auth-form')?.getAttribute('data-mode')).toBe('forgot-password');
  });
});
