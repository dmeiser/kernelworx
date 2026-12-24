import { useRef, useState } from 'react';
import { Alert, Box, FormControlLabel, Link, Radio, Stack, Typography } from '@mui/material';
import { decodeQrLink, sanitizeQrLink } from '../../lib/qrDecode';
import type { PublicPaymentMethodView } from './publicOrderTypes';

export const QR_NO_LINK_HINT = 'Scan this code from another device, or ask the seller how to pay.';

interface QrImageBlockProps {
  methodName: string;
  qrCodeUrl: string;
  onQrExpired?: () => void;
}

const QrImageBlock: React.FC<QrImageBlockProps> = ({ methodName, qrCodeUrl, onQrExpired }) => {
  const imageRef = useRef<HTMLImageElement | null>(null);
  const [decodedLink, setDecodedLink] = useState<string | null>(null);

  const handleImageLoad = () => {
    setDecodedLink(sanitizeQrLink(decodeQrLink(imageRef.current)));
  };

  return (
    <Box sx={{ pl: 3 }}>
      {/* crossOrigin="anonymous" avoids tainted-canvas getImageData failures in qrDecode;
          referrerPolicy="no-referrer" suppresses Referer as defense-in-depth beyond CloudFront's
          strict-origin-when-cross-origin, so /o/<profileId>/<token> never leaks to S3 access logs. */}
      <Box
        ref={imageRef}
        component="img"
        src={qrCodeUrl}
        alt={`Payment QR code for ${methodName}`}
        crossOrigin="anonymous"
        referrerPolicy="no-referrer"
        onLoad={handleImageLoad}
        onError={onQrExpired}
        sx={{ maxWidth: 220, maxHeight: 220, display: 'block', mb: 1 }}
      />
      {decodedLink ? (
        // noreferrer prevents leaking the capability URL in Referer on click.
        <Link
          href={decodedLink}
          target="_blank"
          rel="noopener noreferrer"
          underline="always"
          data-testid="decoded-payment-link"
        >
          {decodedLink}
        </Link>
      ) : (
        <Typography variant="body2" color="text.secondary" data-testid="qr-no-link-hint">
          {QR_NO_LINK_HINT}
        </Typography>
      )}
    </Box>
  );
};

interface PaymentMethodChoiceProps {
  method: PublicPaymentMethodView;
  selected: boolean;
  onSelect: (name: string) => void;
  onQrExpired?: () => void;
}

export const PaymentMethodChoice: React.FC<PaymentMethodChoiceProps> = ({
  method,
  selected,
  onSelect,
  onQrExpired,
}) => (
  <Stack spacing={1} data-testid={`payment-method-${method.name}`}>
    <FormControlLabel
      data-testid={`payment-label-${method.name}`}
      control={<Radio checked={selected} name="paymentMethod" onChange={() => onSelect(method.name)} sx={{ p: 0 }} />}
      label={<Typography variant="body1">{method.name}</Typography>}
      onClick={() => onSelect(method.name)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') onSelect(method.name);
      }}
      sx={{ display: 'flex', alignItems: 'center', gap: 1, cursor: 'pointer', m: 0 }}
    />

    {selected && method.qrCodeUrl ? (
      <QrImageBlock methodName={method.name} qrCodeUrl={method.qrCodeUrl} onQrExpired={onQrExpired} />
    ) : null}

    {selected && !method.qrCodeUrl ? (
      <Alert severity="info" sx={{ ml: 3 }} data-testid="payment-no-qr">
        No QR code was uploaded for this method. The seller will tell you how to pay.
      </Alert>
    ) : null}
  </Stack>
);

export default PaymentMethodChoice;
