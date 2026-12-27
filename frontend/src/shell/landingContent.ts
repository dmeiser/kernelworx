import type { MuiIconName } from '../lib/muiIcons';

export interface ProblemItem {
  readonly title: string;
  readonly text: string;
}

export interface ValuePillarItem {
  readonly icon: MuiIconName;
  readonly title: string;
  readonly description: string;
}

export interface StepItem {
  readonly number: number;
  readonly title: string;
  readonly description: string;
}

export interface FeatureZigItem {
  readonly kicker: string;
  readonly title: string;
  readonly description: string;
  readonly image: string;
  readonly imageAlt: string;
  readonly reverse?: boolean;
}

export interface StatItem {
  readonly value: string;
  readonly label: string;
}

export interface FaqItem {
  readonly question: string;
  readonly answer: string;
  readonly hasAccountLinks?: boolean;
}

export const PROBLEM_ITEMS: readonly ProblemItem[] = [
  {
    title: 'Orders start on paper',
    text: 'Paper forms travel through backpacks, cars, and kitchens before they reach you.',
  },
  {
    title: 'Payments pile up',
    text: 'Cash, checks, Venmo, QR codes — every family pays differently, and you have to keep track.',
  },
  {
    title: 'The count never matches',
    text: 'You add everything up, and the total is different every time.',
  },
];

export const VALUE_PILLARS: readonly ValuePillarItem[] = [
  {
    icon: 'Check',
    title: 'Seller profiles',
    description: 'Create a profile for each Scout. Track orders, payments, and progress without the paper.',
  },
  {
    icon: 'Add',
    title: 'Orders and payments together',
    description: 'Record the order, log the payment, and see who paid with cash, check, or an app — all in one place.',
  },
  {
    icon: 'Assessment',
    title: 'Reports when you need them',
    description:
      'See totals and payments at a glance. Export to Excel or CSV for your Scout, or work with your unit to run one report for the whole Pack.',
  },
];

export const STEP_ITEMS: readonly StepItem[] = [
  {
    number: 1,
    title: 'Create your unit',
    description: 'Sign up, add your Scouts, and set up your first fundraising campaign in minutes.',
  },
  {
    number: 2,
    title: 'Take orders',
    description: 'Record customer orders, payment methods, and contact details as sales come in.',
  },
  {
    number: 3,
    title: 'Share & report',
    description: 'Collaborate with your unit and export reports for unit submission or parent reconciliation.',
  },
];

export const FEATURE_ZIGS: readonly FeatureZigItem[] = [
  {
    kicker: 'Seller profiles',
    title: 'Organize your sellers',
    description:
      "Create and manage multiple Scout profiles. Track each seller's campaigns, orders, and progress over time.",
    image: '/marketing/scouts-page.png',
    imageAlt: 'My Scouts page showing seller management',
  },
  {
    kicker: 'Collaboration',
    title: 'Share with your unit',
    description:
      'Share profiles with parents and unit leaders with flexible read or write permissions. Invite codes make it easy.',
    image: '/marketing/collaborate-page.png',
    imageAlt: 'Invite codes for sharing a Scout profile',
    reverse: true,
  },
  {
    kicker: 'Payments',
    title: 'Flexible payments',
    description:
      'Set up custom payment methods, add QR codes for easy access, and mark orders as paid so nothing slips through the cracks.',
    image: '/marketing/payment-methods-page.png',
    imageAlt: 'Payment Methods page showing built-in and custom payment options',
  },
  {
    kicker: 'Reports',
    title: 'Run reports',
    description:
      'Generate detailed sales reports in Excel or CSV format. Track totals and order details for any campaign.',
    image: '/marketing/reports-page.png',
    imageAlt: 'Sales report with CSV and Excel export buttons',
    reverse: true,
  },
];

export const STAT_ITEMS: readonly StatItem[] = [
  { value: '$0', label: 'Always free' },
  { value: '100%', label: 'Open source (MIT)' },
  { value: '2 min', label: 'Setup time' },
];

export const FAQ_ITEMS: readonly FaqItem[] = [
  {
    question: 'What is KernelWorx?',
    answer:
      "KernelWorx helps parents of Scouting America Scouts manage their Scout's popcorn sales. It brings seller profiles, orders, payments, and reporting into one place so nobody has to juggle paper sheets or rebuild spreadsheets by hand.",
  },
  {
    question: 'Is KernelWorx really free?',
    answer:
      'Yes. The site is free to use — no subscriptions, no paid features. It is volunteer-run and open-source under the MIT license.',
  },
  {
    question: 'How do I share a Scout profile with another parent or leader?',
    answer:
      'From any seller profile, send an invite code or share the profile directly by email. You choose whether the recipient gets read-only or full write access, and you can revoke access at any time.',
  },
  {
    question: 'Is my data secure?',
    answer:
      'Your data is stored in AWS with encryption in transit and at rest. KernelWorx does not sell or share your personal information. You can delete your account and all associated data at any time from Account Settings.',
  },
  {
    question: 'How do I delete my account and data?',
    answer: '',
    hasAccountLinks: true,
  },
];

export const STORY_PARAGRAPHS: readonly string[] = [
  "As a parent of a Cub Scout and a Den Leader, I never felt like I had a handle on popcorn season. No matter how organized I tried to be, I was juggling paper sales sheets, payment apps, and a spreadsheet that never matched the order forms. My own handwriting didn't make the order forms any clearer.",
  "Out selling door-to-door, I'd write down an order, then pull out my phone and fumble between payment apps trying to find the right QR code while they waited. Then I'd go home and build a spreadsheet because I needed to total up multiple order forms, and the paper sheets made that painful. The spreadsheet helped, but it meant retyping every order while trying to decode my own writing.",
  "I was doing this for one Scout. Our Pack Kernel had to repeat this process for every Scout in the Pack — paper orders, payments turned in by families, and making sure the Pack's final numbers added up across all the individual forms. It was a lot to ask of a volunteer — and it made selling popcorn harder for both parents and Scouts.",
  'I started asking a simple question: How could popcorn season be easier — not just for me, but for the Pack, the parents, and the Scouts?',
  'KernelWorx is my answer. It brings orders, seller profiles, payments, and reporting into one place so nobody has to juggle paper sheets or rebuild spreadsheets by hand. As an Eagle Scout and Order of the Arrow Brotherhood member, I built it because I care about helping Scouting volunteers succeed.',
  'The site is free to use — no subscriptions, no paid features. If KernelWorx saves you time or hassle, please consider sponsoring through GitHub Sponsors. Any sponsorship helps defray the cost of hosting and development. KernelWorx is not a non-profit, so donations are not tax deductible.',
];
