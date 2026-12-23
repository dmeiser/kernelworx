export async function uploadToS3(
  uploadUrl: string,
  fields: string | Record<string, unknown>,
  file: File,
  errorMessage = 'Failed to upload file to S3',
): Promise<void> {
  const parsedFields = typeof fields === 'string' ? JSON.parse(fields) : fields;
  const formData = new FormData();
  Object.entries(parsedFields as Record<string, string>).forEach(([key, value]) => {
    formData.append(key, value);
  });
  formData.append('file', file);

  const response = await fetch(uploadUrl, { method: 'POST', body: formData });
  if (!response.ok) {
    throw new Error(errorMessage);
  }
}
