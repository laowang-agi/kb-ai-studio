export default function BackendDataUnavailable({ sectionLabel }: { sectionLabel: string }) {
  return (
    <div className="animate-fade-in flex h-full items-center justify-center">
      <div className="max-w-md rounded-3xl border border-gray-200 bg-white px-8 py-10 text-center shadow-sm">
        <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-gray-100 text-gray-500">
          <i className="fa-solid fa-plug-circle-xmark text-2xl"></i>
        </div>
        <h3 className="mt-5 text-xl font-black text-gray-900">{sectionLabel}</h3>
        <p className="mt-3 text-sm leading-6 text-gray-500">
          当前后端未连接，暂时无法读取或保存这部分配置。后端恢复后，我们可以继续管理这里的内容。
        </p>
      </div>
    </div>
  )
}
