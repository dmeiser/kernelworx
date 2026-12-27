/* cspell:ignore appbar */
import { createIcon, createWordmark, el } from './dom';
import {
  FAQ_ITEMS,
  FEATURE_ZIGS,
  PROBLEM_ITEMS,
  STAT_ITEMS,
  STEP_ITEMS,
  STORY_PARAGRAPHS,
  VALUE_PILLARS,
  type FaqItem,
  type FeatureZigItem,
  type StepItem,
} from './landingContent';

const SPONSOR_URL = 'https://github.com/sponsors/dmeiser';
const SOURCE_URL = 'https://github.com/dmeiser/kernelworx';
const PRIVACY_EMAIL = 'privacy@kernelworx.app';

function createExternalLink(href: string, text: string, className?: string): HTMLAnchorElement {
  return el('a', {
    className,
    text,
    attrs: { href, target: '_blank', rel: 'noopener noreferrer' },
  });
}

function createLandingHeader(isHome: boolean): HTMLElement {
  const hash = (id: string) => (isHome ? `#${id}` : `/#${id}`);
  const nav = el('div', {
    className: 'kw-landing-nav',
    children: [
      el('a', { text: 'How it works', attrs: { href: hash('how-it-works') } }),
      el('a', { text: 'Features', attrs: { href: hash('features') } }),
      el('a', { text: 'Our story', attrs: { href: '/story', 'data-nav': true } }),
      el('a', { text: 'FAQ', attrs: { href: hash('faq') } }),
    ],
  });
  const actions = el('div', {
    className: 'kw-landing-header-actions',
    children: [
      el('button', {
        className: 'kw-btn kw-btn--text kw-btn--sm',
        text: 'Sign in',
        attrs: { type: 'button', 'data-nav': '/login' },
      }),
      el('button', {
        className: 'kw-btn kw-btn--primary kw-btn--sm',
        text: 'Get started',
        attrs: { type: 'button', 'data-nav': '/login' },
      }),
    ],
  });
  return el('header', {
    className: 'kw-appbar kw-appbar--sticky',
    children: [
      el('div', {
        className: 'kw-landing-header-inner',
        children: [createWordmark('/', 'button'), nav, actions],
      }),
    ],
  });
}

function createFooterColumn(heading: string, links: HTMLAnchorElement[]): HTMLElement {
  return el('div', {
    className: 'kw-footer-col',
    children: [
      el('h6', { className: 'kw-footer-heading', text: heading }),
      el('div', { className: 'kw-footer-links', children: links }),
    ],
  });
}

function createLandingFooter(isHome: boolean): HTMLElement {
  const hash = (id: string) => (isHome ? `#${id}` : `/#${id}`);
  const brandCol = el('div', {
    className: 'kw-footer-brand',
    children: [
      el('h6', {
        className: 'kw-footer-wordmark',
        children: [
          el('span', { className: 'kw-wordmark-kernel', text: 'Kernel' }),
          el('span', { className: 'kw-wordmark-worx', text: 'Worx' }),
        ],
      }),
      el('p', {
        className: 'kw-body2',
        text: 'Track orders, manage sellers, and generate reports for your Scouting America popcorn sale — all in one simple, secure place.',
      }),
    ],
  });
  const productCol = createFooterColumn('Product', [
    el('a', { text: 'How it works', attrs: { href: hash('how-it-works') } }),
    el('a', { text: 'Features', attrs: { href: hash('features') } }),
    el('a', { text: 'Our story', attrs: { href: '/story', 'data-nav': true } }),
    el('a', { text: 'FAQ', attrs: { href: hash('faq') } }),
  ]);
  const projectCol = createFooterColumn('Project', [
    createExternalLink(SPONSOR_URL, 'Sponsor'),
    createExternalLink(SOURCE_URL, 'Source'),
  ]);
  const resourcesCol = createFooterColumn('Resources', [
    el('a', { text: 'Privacy', attrs: { href: '/privacy', 'data-nav': true } }),
    el('a', { text: 'Contact', attrs: { href: `mailto:${PRIVACY_EMAIL}` } }),
  ]);
  return el('footer', {
    className: 'kw-footer',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          el('div', { className: 'kw-footer-grid', children: [brandCol, productCol, projectCol, resourcesCol] }),
          el('div', { className: 'kw-footer-bottom', text: '© KernelWorx · Popcorn Sales Made Easy' }),
        ],
      }),
    ],
  });
}

function createBrowserFrame(imageSrc: string, alt: string, hero = false): HTMLDivElement {
  return el('div', {
    className: 'kw-browser-frame',
    children: [
      el('div', {
        className: 'kw-browser-bar',
        children: [
          el('div', {
            className: 'kw-browser-dots',
            children: [
              el('span', { className: 'kw-browser-dot kw-browser-dot--red' }),
              el('span', { className: 'kw-browser-dot kw-browser-dot--yellow' }),
              el('span', { className: 'kw-browser-dot kw-browser-dot--green' }),
            ],
          }),
          el('div', { className: 'kw-browser-url', text: 'kernelworx.com' }),
        ],
      }),
      el('img', {
        className: hero ? 'kw-frame-img kw-frame-img--hero' : 'kw-frame-img',
        attrs: { src: imageSrc, alt },
      }),
    ],
  });
}

function createSectionHead(kicker: string, title: string, subtitle: string): HTMLDivElement {
  return el('div', {
    className: 'kw-section-head',
    children: [
      el('span', { className: 'kw-overline kw-landing-overline', text: kicker }),
      el('h2', { className: 'kw-landing-section-title', text: title }),
      subtitle ? el('p', { className: 'kw-subtitle1', text: subtitle }) : null,
    ],
  });
}

const STEP_SVG_MARKUP: Record<number, string> = {
  1: '<rect x="14" y="40" width="92" height="9" rx="4.5" fill="#595959"></rect><rect x="14" y="58" width="58" height="9" rx="4.5" fill="#595959"></rect><rect x="14" y="80" width="40" height="14" rx="7" fill="#1976d2"></rect>',
  2: '<rect x="14" y="38" width="44" height="38" rx="6" fill="none" stroke="#595959" stroke-width="2"></rect><rect x="66" y="38" width="44" height="38" rx="6" fill="none" stroke="#1976d2" stroke-width="2"></rect><rect x="14" y="84" width="96" height="9" rx="4.5" fill="#595959"></rect>',
  3: '<path d="M16 70l20 16 28-44" fill="none" stroke="#1976d2" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"></path><rect x="72" y="44" width="38" height="9" rx="4.5" fill="#595959"></rect><rect x="72" y="64" width="26" height="9" rx="4.5" fill="#595959"></rect>',
};

function createStepSvg(stepNumber: number): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 124 108');
  svg.setAttribute('width', '100%');
  svg.setAttribute('height', '100%');
  svg.setAttribute('aria-hidden', 'true');
  // Static decorative SVG shapes for the three marketing steps.
  svg.innerHTML = STEP_SVG_MARKUP[stepNumber] ?? STEP_SVG_MARKUP[3];
  return svg;
}

function createStepCard(step: StepItem): HTMLElement {
  return el('div', {
    className: 'kw-stack',
    children: [
      el('div', { className: 'kw-step-illustration', children: [createStepSvg(step.number)] }),
      el('div', {
        children: [
          el('div', {
            className: 'kw-step-head',
            children: [
              el('span', { className: 'kw-step-badge', text: String(step.number) }),
              el('h5', { className: 'kw-h5', text: step.title }),
            ],
          }),
          el('p', { className: 'kw-body2 kw-step-desc', text: step.description }),
        ],
      }),
    ],
  });
}

function createFeatureZig(item: FeatureZigItem): HTMLElement {
  const copy = el('div', {
    className: 'kw-feature-copy',
    children: [
      el('span', { className: 'kw-overline kw-landing-overline', text: item.kicker }),
      el('h3', { className: 'kw-landing-feature-title', text: item.title }),
      el('p', { className: 'kw-subtitle1', text: item.description }),
    ],
  });
  const media = el('div', {
    className: 'kw-feature-media',
    children: [createBrowserFrame(item.image, item.imageAlt)],
  });
  return el('div', {
    className: item.reverse ? 'kw-feature-zig kw-feature-zig--reverse' : 'kw-feature-zig',
    children: [copy, media],
  });
}

function createFaqItem(item: FaqItem, isOpen: boolean): HTMLDivElement {
  const answerBody = el('p', { className: 'kw-body2' });
  if (item.hasAccountLinks) {
    answerBody.append(
      'You can delete your account from ',
      el('a', { text: 'Account Settings', attrs: { href: '/account/settings', 'data-nav': true } }),
      ', or email ',
      el('a', { text: PRIVACY_EMAIL, attrs: { href: `mailto:${PRIVACY_EMAIL}` } }),
      ' for assistance.',
    );
  } else {
    answerBody.textContent = item.answer;
  }
  const trigger = el('button', {
    className: 'kw-accordion-trigger',
    attrs: { type: 'button', 'aria-expanded': isOpen ? 'true' : 'false' },
    children: [
      el('h6', { className: 'kw-accordion-title', text: item.question }),
      el('span', { className: 'kw-accordion-icon', children: [createIcon('Add')] }),
    ],
  });
  const body = el('div', {
    className: 'kw-accordion-body',
    attrs: { hidden: !isOpen },
    children: [answerBody],
  });
  const wrapper = el('div', {
    className: 'kw-accordion',
    attrs: { 'data-open': isOpen ? 'true' : 'false' },
    children: [el('h3', { className: 'kw-accordion-heading', children: [trigger] }), body],
  });
  trigger.addEventListener('click', () => {
    const nextOpen = trigger.getAttribute('aria-expanded') !== 'true';
    trigger.setAttribute('aria-expanded', nextOpen ? 'true' : 'false');
    wrapper.setAttribute('data-open', nextOpen ? 'true' : 'false');
    body.hidden = !nextOpen;
  });
  return wrapper;
}

function buildLandingMain(): HTMLElement {
  const hero = el('section', {
    className: 'kw-landing-hero',
    children: [
      el('div', {
        className: 'kw-hero-inner',
        children: [
          el('h1', {
            className: 'kw-hero-title',
            children: ['Use it on your own.', document.createElement('br'), 'Use it with the Pack.'],
          }),
          el('p', {
            className: 'kw-hero-subtitle',
            text: 'Track orders, manage sellers, and generate reports for your Scouting America popcorn sale — all in one simple, secure place.',
          }),
          el('div', {
            className: 'kw-row kw-row--center kw-hero-ctas',
            children: [
              el('button', {
                className: 'kw-btn kw-btn--primary kw-btn--lg',
                text: 'Get started',
                attrs: { type: 'button', 'data-nav': '/login' },
              }),
              el('a', {
                className: 'kw-btn kw-btn--outlined kw-btn--lg',
                text: 'See how it works',
                attrs: { href: '#how-it-works' },
              }),
            ],
          }),
          el('span', { className: 'kw-caption kw-hero-caption', text: 'Always free · 2-minute setup' }),
        ],
      }),
      el('div', {
        className: 'kw-hero-frame',
        children: [createBrowserFrame('/marketing/home-page.png', 'KernelWorx dashboard preview', true)],
      }),
    ],
  });

  const trust = el('div', {
    className: 'kw-container kw-text-center kw-landing-trust',
    children: [el('p', { className: 'kw-body2', text: 'Made by a Scout parent, for Scout parents.' })],
  });

  const problem = el('section', {
    className: 'kw-section',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          createSectionHead(
            'Popcorn season',
            "It's a lot to keep straight.",
            'Most units still juggle paper forms, mixed payments, and the same question: are we sure these numbers are right?',
          ),
          el('div', {
            className: 'kw-problem-grid',
            children: PROBLEM_ITEMS.map((item) =>
              el('div', {
                className: 'kw-card',
                children: [
                  el('div', {
                    className: 'kw-card-content',
                    children: [
                      el('div', {
                        className: 'kw-problem-row',
                        children: [
                          el('span', { className: 'kw-problem-dot' }),
                          el('div', {
                            children: [
                              el('h5', { className: 'kw-h5 kw-problem-title', text: item.title }),
                              el('p', { className: 'kw-body2', text: item.text }),
                            ],
                          }),
                        ],
                      }),
                    ],
                  }),
                ],
              }),
            ),
          }),
        ],
      }),
    ],
  });

  const pillars = el('section', {
    className: 'kw-section kw-section--paper',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          createSectionHead(
            'What KernelWorx does',
            'One place for the whole sale.',
            'Seller profiles, orders, and payments — together, so you can focus on helping your Scout.',
          ),
          el('div', {
            className: 'kw-pillars-grid',
            children: VALUE_PILLARS.map((pillar) =>
              el('div', {
                className: 'kw-card',
                children: [
                  el('div', {
                    className: 'kw-card-content kw-stack',
                    children: [
                      el('span', { className: 'kw-pillar-icon', children: [createIcon(pillar.icon, 'kw-icon--sm')] }),
                      el('h5', { className: 'kw-h5', text: pillar.title }),
                      el('p', { className: 'kw-body2', text: pillar.description }),
                    ],
                  }),
                ],
              }),
            ),
          }),
        ],
      }),
    ],
  });

  const howItWorks = el('section', {
    className: 'kw-section',
    attrs: { id: 'how-it-works' },
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          createSectionHead(
            'How it works',
            'Up and running in three steps',
            'Set up your unit, add your Scouts, and start selling.',
          ),
          el('div', { className: 'kw-steps-grid', children: STEP_ITEMS.map(createStepCard) }),
        ],
      }),
    ],
  });

  const midCta = el('div', {
    className: 'kw-container kw-landing-mid-cta-wrap',
    children: [
      el('div', {
        className: 'kw-mid-cta',
        children: [
          el('div', {
            children: [
              el('h3', { className: 'kw-mid-cta-title', text: 'Set up your unit in minutes' }),
              el('p', { className: 'kw-body2', text: 'Always free · 2-minute setup' }),
            ],
          }),
          el('button', {
            className: 'kw-btn kw-btn--primary kw-btn--lg',
            text: 'Get started',
            attrs: { type: 'button', 'data-nav': '/login' },
          }),
        ],
      }),
    ],
  });

  const features = el('section', {
    className: 'kw-section kw-section--paper',
    attrs: { id: 'features' },
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          createSectionHead(
            'A closer look',
            'Built for the way real units work',
            'Designed to save time for parents, Scouts, and Pack volunteers.',
          ),
          el('div', { className: 'kw-feature-list', children: FEATURE_ZIGS.map(createFeatureZig) }),
        ],
      }),
    ],
  });

  const stats = el('section', {
    className: 'kw-stats-band',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          el('div', {
            className: 'kw-stats-grid kw-text-center',
            children: STAT_ITEMS.map((stat) =>
              el('div', {
                children: [
                  el('h2', { className: 'kw-stats-value', text: stat.value }),
                  el('div', { className: 'kw-stats-label', text: stat.label }),
                ],
              }),
            ),
          }),
        ],
      }),
    ],
  });

  const faq = el('section', {
    className: 'kw-section kw-section--paper',
    attrs: { id: 'faq' },
    children: [
      el('div', {
        className: 'kw-container kw-container--md',
        children: [
          createSectionHead('Before you ask', 'Your questions, answered', ''),
          ...FAQ_ITEMS.map((item, idx) => createFaqItem(item, idx === 0)),
        ],
      }),
    ],
  });

  const finalCta = el('section', {
    className: 'kw-section',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          el('div', {
            className: 'kw-final-cta',
            children: [
              el('h2', { className: 'kw-final-cta-title', text: 'Start selling smarter with KernelWorx today' }),
              el('p', {
                className: 'kw-final-cta-copy',
                text: 'Built for parents and Units. Use it on your own or with the whole pack.',
              }),
              el('div', {
                className: 'kw-row kw-row--center',
                children: [
                  el('button', {
                    className: 'kw-btn kw-btn--inverse kw-btn--lg',
                    text: 'Get started',
                    attrs: { type: 'button', 'data-nav': '/login' },
                  }),
                  el('a', {
                    className: 'kw-btn kw-btn--inverse-text kw-btn--lg',
                    attrs: { href: SPONSOR_URL, target: '_blank', rel: 'noopener noreferrer' },
                    children: [createIcon('Favorite', 'kw-icon--sm'), 'Sponsor KernelWorx'],
                  }),
                ],
              }),
              el('p', { className: 'kw-final-cta-caption', text: 'Always free · Open source' }),
            ],
          }),
        ],
      }),
    ],
  });

  return el('main', {
    children: [hero, trust, problem, pillars, howItWorks, midCta, features, stats, faq, finalCta],
  });
}

export function renderLandingPage(): HTMLElement {
  return el('div', {
    className: 'kw-landing',
    children: [createLandingHeader(true), buildLandingMain(), createLandingFooter(true)],
  });
}

function createPrivacyList(
  items: readonly { primary: string; secondary?: string }[],
  spaced = false,
): HTMLUListElement {
  return el('ul', {
    className: spaced ? 'kw-privacy-list kw-privacy-list--spaced' : 'kw-privacy-list',
    children: items.map((item) =>
      el('li', {
        className: item.secondary ? 'kw-privacy-list__item--multiline' : 'kw-privacy-list__item',
        children: [
          el('span', { className: 'kw-privacy-list__primary', text: item.primary }),
          item.secondary ? el('span', { className: 'kw-privacy-list__secondary', text: item.secondary }) : null,
        ],
      }),
    ),
  });
}

export function renderPrivacyPage(): HTMLElement {
  const content = el('div', {
    className: 'kw-card-content kw-card-content--lg',
    children: [
      el('span', { className: 'kw-overline kw-landing-overline', text: 'Legal' }),
      el('h1', { className: 'kw-h4 kw-privacy-title', text: 'Privacy Policy' }),
      el('p', { className: 'kw-body2 kw-privacy-date', text: 'Last Updated: January 23, 2026' }),
      el('hr', { className: 'kw-divider kw-divider--after-date' }),
      el('h6', { className: 'kw-h6 kw-privacy-section-title', text: 'About This Service' }),
      el('p', {
        className: 'kw-body1 kw-privacy-paragraph',
        text: 'KernelWorx is a volunteer-run application designed to help Scouting America units manage their popcorn fundraising campaigns. This service is provided free of charge to support youth development programs.',
      }),
      el('h6', { className: 'kw-h6 kw-privacy-section-title', text: 'Information We Collect' }),
      el('p', {
        className: 'kw-body1 kw-privacy-paragraph',
        text: 'We collect only the information necessary to provide the service:',
      }),
      createPrivacyList([
        {
          primary: 'Account Information',
          secondary: 'Email address, name, and authentication credentials (if using email/password login)',
        },
        {
          primary: 'Seller Profiles',
          secondary: 'Names of Scouts you create profiles for (first name, last name, optional unit/den information)',
        },
        {
          primary: 'Campaign Data',
          secondary: 'Product catalogs, orders, customer information (names, amounts), and sales reports',
        },
        {
          primary: 'Social Login',
          secondary: 'If you use Google or Facebook to sign in, we receive your email and name from those providers',
        },
      ]),
      el('h6', { className: 'kw-h6 kw-privacy-section-title', text: 'How We Use Your Information' }),
      el('p', { className: 'kw-body1 kw-privacy-paragraph', text: 'Your information is used solely to:' }),
      createPrivacyList([
        { primary: 'Provide the popcorn sales management service' },
        { primary: 'Allow you to track and manage fundraising campaigns' },
        { primary: 'Enable sharing of profiles with other adult leaders (when you grant permission)' },
        { primary: 'Generate sales reports and QR codes for payment collection' },
      ]),
      el('h6', { className: 'kw-h6 kw-privacy-section-title', text: 'Data Storage and Security' }),
      el('p', {
        className: 'kw-body1 kw-privacy-paragraph',
        text: 'Your data is stored securely in AWS (Amazon Web Services) using industry-standard encryption. We do not sell, rent, or share your personal information with third parties except as required to operate the service (e.g., AWS hosting).',
      }),
      el('h6', { className: 'kw-h6 kw-privacy-section-title', text: 'Data Retention' }),
      el('p', {
        className: 'kw-body1 kw-privacy-paragraph',
        text: 'We retain your data for as long as you maintain an active account. You may delete your account and all associated data at any time (see "Your Data Deletion Rights" below).',
      }),
      el('h6', { className: 'kw-h6 kw-privacy-section-title', text: 'Third-Party Services' }),
      el('p', { className: 'kw-body1 kw-privacy-paragraph', text: 'We use the following third-party services:' }),
      createPrivacyList([
        {
          primary: 'Amazon Web Services (AWS)',
          secondary: 'Cloud hosting, database, authentication (Cognito), and file storage',
        },
        {
          primary: 'Google Sign-In (optional)',
          secondary: "Social login authentication - subject to Google's privacy policy",
        },
      ]),
      el('hr', { className: 'kw-divider kw-divider--section' }),
      el('section', {
        className: 'kw-privacy-deletion-box',
        children: [
          el('div', {
            className: 'kw-privacy-deletion-head',
            children: [
              el('span', { className: 'kw-privacy-deletion-icon', children: [createIcon('Delete')] }),
              el('h2', { className: 'kw-h5 kw-privacy-deletion-title', text: 'Your Data Deletion Rights' }),
            ],
          }),
          el('p', {
            className: 'kw-body1 kw-privacy-paragraph',
            text: 'You have the right to delete your account and all associated data at any time. This will permanently remove:',
          }),
          createPrivacyList([
            { primary: 'Your account and login credentials' },
            { primary: 'All seller profiles you created' },
            { primary: 'All campaigns, orders, and customer data' },
            { primary: 'All reports and uploaded files (QR codes, etc.)' },
            { primary: 'All shares and invitations' },
          ]),
          el('h6', { className: 'kw-h6 kw-privacy-section-title', text: 'How to Delete Your Data' }),
          el('p', {
            className: 'kw-body1 kw-privacy-paragraph kw-font-semibold',
            text: 'Option 1: Self-Service (Recommended)',
          }),
          createPrivacyList(
            [
              { primary: '1. Log in to your account' },
              { primary: '2. Go to Settings (click your profile icon in the top right)' },
              { primary: "3. Click 'Account Settings'" },
              { primary: "4. Scroll to the bottom and click 'Delete My Account'" },
              { primary: '5. Confirm the deletion (this action cannot be undone)' },
            ],
            true,
          ),
          el('p', { className: 'kw-body1 kw-privacy-paragraph kw-font-semibold', text: 'Option 2: Contact Us' }),
          el('p', {
            className: 'kw-body1 kw-privacy-paragraph',
            text: "If you're unable to access your account or prefer assistance, send an email to:",
          }),
          el('p', { className: 'kw-privacy-email', text: PRIVACY_EMAIL }),
          el('p', {
            className: 'kw-body1 kw-privacy-important',
            text: '⚠️ Important: You must send the email from the email address registered to your account. We verify account deletion requests by email address only.',
          }),
          el('p', {
            className: 'kw-body2 kw-privacy-note',
            text: 'Note: Account deletion is permanent and cannot be undone. Please export any reports you need before deleting your account.',
          }),
        ],
      }),
      el('hr', { className: 'kw-divider kw-divider--section' }),
      el('h6', { className: 'kw-h6 kw-privacy-section-title', text: 'Contact Us' }),
      el('p', {
        className: 'kw-body1 kw-privacy-paragraph',
        text: 'If you have questions about this privacy policy or your data, please contact us at:',
      }),
      el('p', { className: 'kw-privacy-email', text: PRIVACY_EMAIL }),
      el('h6', { className: 'kw-h6 kw-privacy-section-title', text: 'Changes to This Policy' }),
      el('p', {
        className: 'kw-body1 kw-privacy-paragraph',
        text: 'We may update this privacy policy from time to time. The "Last Updated" date at the top will reflect any changes. Continued use of the service after changes constitutes acceptance of the updated policy.',
      }),
      el('div', {
        className: 'kw-privacy-notice-box',
        children: [
          el('p', {
            className: 'kw-body2',
            children: [
              el('strong', { text: 'Volunteer Service:' }),
              ' This application is provided as a free volunteer service to support Scouting America fundraising activities. While we strive to maintain the highest standards of data security and privacy, this service is provided "as is" without warranties.',
            ],
          }),
        ],
      }),
    ],
  });
  const card = el('article', {
    className: 'kw-card',
    children: [content],
  });
  return el('div', {
    className: 'kw-landing',
    children: [
      createLandingHeader(false),
      el('div', { className: 'kw-container kw-container--md kw-privacy-container', children: [card] }),
      createLandingFooter(false),
    ],
  });
}

export function renderStoryPage(): HTMLElement {
  return el('div', {
    className: 'kw-landing',
    children: [
      createLandingHeader(false),
      el('div', {
        className: 'kw-container kw-container--md kw-story-container kw-stack kw-stack--lg',
        children: [
          el('div', {
            className: 'kw-text-center',
            children: [
              el('span', { className: 'kw-overline kw-landing-overline', text: 'Our story' }),
              el('h1', { className: 'kw-h2 kw-story-title', text: 'The Story of KernelWorx' }),
              el('h6', {
                className: 'kw-story-subtitle',
                text: 'Built because popcorn season felt harder than it had to be.',
              }),
            ],
          }),
          el('article', {
            className: 'kw-card',
            children: [
              el('div', {
                className: 'kw-story-card-content kw-stack kw-stack--lg',
                children: STORY_PARAGRAPHS.map((text) => el('p', { className: 'kw-body1', text })),
              }),
            ],
          }),
          el('div', {
            className: 'kw-row kw-row--center',
            children: [
              el('a', {
                className: 'kw-btn kw-btn--primary kw-btn--lg kw-story-sponsor-btn',
                attrs: { href: SPONSOR_URL, target: '_blank', rel: 'noopener noreferrer' },
                children: [createIcon('Favorite'), 'Sponsor KernelWorx'],
              }),
            ],
          }),
        ],
      }),
      createLandingFooter(false),
    ],
  });
}

export function renderAuthPage(mode: 'login' | 'signup' | 'forgot-password'): HTMLElement {
  const authForm = document.createElement('kw-auth-form');
  authForm.setAttribute('data-mode', mode);
  const pageClass = mode === 'signup' ? 'kw-auth-page kw-auth-page--signup' : 'kw-auth-page';
  const cardClass = mode === 'signup' ? 'kw-card kw-auth-card kw-auth-card--wide' : 'kw-card kw-auth-card';
  return el('div', {
    className: pageClass,
    children: [
      el('div', {
        className: cardClass,
        children: [
          el('div', {
            className: 'kw-card-content kw-card-content--auth',
            children: [authForm],
          }),
        ],
      }),
    ],
  });
}
