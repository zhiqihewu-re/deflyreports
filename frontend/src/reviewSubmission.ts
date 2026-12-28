// IndexedDB transactions serialize reservations across tabs on HTTP as well as HTTPS.
let database: Promise<IDBDatabase> | undefined;

function submissions() {
  if (!database) {
    database = new Promise<IDBDatabase>((resolve, reject) => {
      const opening = indexedDB.open("defly-review-submissions", 1);
      opening.onupgradeneeded = () => opening.result.createObjectStore("generations");
      opening.onsuccess = () => resolve(opening.result);
      opening.onerror = () => reject(new Error("无法访问浏览器的提交记录。"));
    }).catch((error) => {
      database = undefined;
      throw error;
    });
  }
  return database;
}

export async function submissionGeneration(owner: string): Promise<string | undefined> {
  const db = await submissions();
  return new Promise((resolve, reject) => {
    const reading = db.transaction("generations").objectStore("generations").get(owner);
    reading.onsuccess = () => resolve(reading.result);
    reading.onerror = () => reject(new Error("无法读取浏览器的提交记录。"));
  });
}

export async function reserveSubmission(
  owner: string,
  expected: string | undefined,
  nonce: string,
  reserve: () => void,
) {
  const db = await submissions();
  return new Promise<void>((resolve, reject) => {
    const transaction = db.transaction("generations", "readwrite");
    const records = transaction.objectStore("generations");
    const reading = records.get(owner);
    let failure = new Error("无法保存浏览器的提交记录。");
    transaction.oncomplete = () => resolve();
    transaction.onabort = () => reject(failure);
    reading.onsuccess = () => {
      try {
        if (reading.result !== expected) {
          throw new Error("其他窗口已提交任务，请先核对任务列表，再重新打开上传窗口。");
        }
        reserve();
        records.put(nonce, owner);
      } catch (error) {
        if (error instanceof Error) failure = error;
        transaction.abort();
      }
    };
  });
}
