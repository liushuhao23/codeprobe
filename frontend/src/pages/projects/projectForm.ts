import type { ProjectSaveInput } from '../../api/projectApi'

export const projectFields = [
  { key: 'projectName', label: '项目名称', required: true, rows: 1, limit: 120, hint: '例如：订单管理平台' },
  { key: 'projectDescription', label: '项目描述', required: true, rows: 3, limit: 3000, hint: '这个项目解决了什么问题？' },
  { key: 'techStack', label: '技术栈', required: false, rows: 1, limit: 1000, hint: '例如：Vue 3、TypeScript、Vite，用顿号或逗号分隔' },
  { key: 'workContent', label: '个人职责', required: true, rows: 3, limit: 3000, hint: '你具体负责哪些工作？' },
  { key: 'workResults', label: '项目成果', required: true, rows: 3, limit: 3000, hint: '最终交付了什么？没有量化数据时，可以写实际交付或验证方式。' },
] as const

export type ProjectField = typeof projectFields[number]['key']

export type ProjectFieldErrors = Partial<Record<ProjectField, string>>

/** 校验四项必填和长度限制，技术栈可以为空。 */
export function validateProjectFields(draft: ProjectSaveInput): ProjectFieldErrors {
  const errors: ProjectFieldErrors = {}
  for (const field of projectFields) {
    const value = draft[field.key].trim()
    if (field.required && !value) errors[field.key] = `请填写${field.label}。`
    else if (value.length > field.limit) errors[field.key] = `${field.label}不能超过 ${field.limit} 个字符。`
  }
  return errors
}
