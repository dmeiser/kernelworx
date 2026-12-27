declare module '@alpinejs/csp' {
  interface AlpineInstance {
    data: (name: string, factory: () => Record<string, unknown>) => void;
    start: () => void;
  }

  const Alpine: AlpineInstance;
  export default Alpine;
}
