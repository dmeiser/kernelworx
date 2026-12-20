import { Box, Checkbox, FormControlLabel, FormGroup, Typography } from '@mui/material';

interface PublicSettingsMethodChecklistProps {
  availablePaymentMethods: string[];
  allowedPaymentMethods: string[];
  onChange: (methods: string[]) => void;
  disabled?: boolean;
}

const sameMethod = (a: string, b: string): boolean => a.toLowerCase() === b.toLowerCase();

export const PublicSettingsMethodChecklist: React.FC<PublicSettingsMethodChecklistProps> = ({
  availablePaymentMethods,
  allowedPaymentMethods,
  onChange,
  disabled = false,
}) => {
  return (
    <Box sx={{ mb: 3 }}>
      <Typography variant="h6" gutterBottom>
        Allowed Payment Methods
      </Typography>
      <FormGroup>
        {availablePaymentMethods.map((method) => (
          <FormControlLabel
            key={method}
            control={
              <Checkbox
                checked={allowedPaymentMethods.some((allowed) => sameMethod(allowed, method))}
                onChange={() => {
                  const isAllowed = allowedPaymentMethods.some((allowed) => sameMethod(allowed, method));
                  const updated = isAllowed
                    ? allowedPaymentMethods.filter((allowed) => !sameMethod(allowed, method))
                    : [...allowedPaymentMethods, method];
                  onChange(updated);
                }}
                disabled={disabled}
              />
            }
            label={method}
          />
        ))}
      </FormGroup>
    </Box>
  );
};
