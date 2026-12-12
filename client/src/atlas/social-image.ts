const MAX_SOURCE = 12 * 1024 * 1024
const MAX_UPLOAD = 1024 * 1024
const MAX_EDGE = 1600

// Only the rendered pixels leave the browser, not the camera file, EXIF or original name.
export async function prepareSocialImage(file: File): Promise<File> {
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
    throw new Error('请选择 JPG、PNG 或 WebP 图片。')
  }
  if (file.size > MAX_SOURCE) throw new Error('原图不能超过 12 MB，请换一张较小的图片。')
  const bitmap = await createImageBitmap(file).catch(() => {
    throw new Error('图片无法读取，请重新选择。')
  })
  const canvas = new OffscreenCanvas(1, 1)
  try {
    const context = canvas.getContext('2d', { alpha: false })
    if (!context) throw new Error('当前浏览器无法处理图片。')
    const scale = Math.min(1, MAX_EDGE / Math.max(bitmap.width, bitmap.height))
    for (const factor of [1, 0.72, 0.5]) {
      canvas.width = Math.max(1, Math.round(bitmap.width * scale * factor))
      canvas.height = Math.max(1, Math.round(bitmap.height * scale * factor))
      context.fillStyle = '#fff'
      context.fillRect(0, 0, canvas.width, canvas.height)
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
      const blob = await canvas.convertToBlob({ type: 'image/jpeg', quality: 0.84 })
      if (blob.size <= MAX_UPLOAD) return new File([blob], 'campus.jpg', { type: blob.type })
    }
    throw new Error('图片压缩后仍超过 1 MB，请换一张较小的图片。')
  } finally {
    bitmap.close()
    canvas.width = canvas.height = 0
  }
}
