import { useState, useCallback } from 'react';

interface UseSnackbarReturn {
  message: string | null;
  open: boolean;
  key: number;
  show: (message: string) => void;
  close: () => void;
}

export const useSnackbar = (): UseSnackbarReturn => {
  const [message, setMessage] = useState<string | null>(null);
  const [key, setKey] = useState(0);

  const show = useCallback((newMessage: string) => {
    setMessage(newMessage);
    setKey((prev) => prev + 1);
  }, []);

  const close = useCallback(() => {
    setMessage(null);
  }, []);

  return {
    message,
    open: message !== null,
    key,
    show,
    close,
  };
};
