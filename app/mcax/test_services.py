"""ServiceRegistry 单元测试（标准库 unittest，不引入 pytest）。"""
import threading
import unittest

from mcax.services import (
    ServiceAlreadyRegisteredError,
    ServiceNotFoundError,
    ServiceRegistry,
)


class _DummyService:
    pass


class ServiceRegistryTest(unittest.TestCase):
    def test_register_and_get(self):
        s = ServiceRegistry()
        impl = _DummyService()
        s.register("demo:svc", impl)
        self.assertIs(s.get("demo:svc"), impl)

    def test_duplicate_registration_raises(self):
        s = ServiceRegistry()
        s.register("demo:svc", _DummyService())
        with self.assertRaises(ServiceAlreadyRegisteredError):
            s.register("demo:svc", _DummyService())

    def test_get_missing_raises(self):
        s = ServiceRegistry()
        with self.assertRaises(ServiceNotFoundError):
            s.get("demo:missing")

    def test_try_get_missing_returns_none(self):
        s = ServiceRegistry()
        self.assertIsNone(s.try_get("demo:missing"))

    def test_try_get_registered(self):
        s = ServiceRegistry()
        impl = _DummyService()
        s.register("demo:svc", impl)
        self.assertIs(s.try_get("demo:svc"), impl)

    def test_has(self):
        s = ServiceRegistry()
        self.assertFalse(s.has("demo:svc"))
        s.register("demo:svc", _DummyService())
        self.assertTrue(s.has("demo:svc"))

    def test_register_with_interface(self):
        s = ServiceRegistry()
        s.register("demo:svc", _DummyService(), interface=_DummyService)
        self.assertTrue(s.has("demo:svc"))

    def test_unregister(self):
        s = ServiceRegistry()
        s.register("demo:svc", _DummyService())
        s.unregister("demo:svc")
        self.assertFalse(s.has("demo:svc"))
        # 幂等：重复注销不抛错
        s.unregister("demo:svc")

    def test_registered_names(self):
        s = ServiceRegistry()
        s.register("a:1", _DummyService())
        s.register("b:2", _DummyService())
        self.assertCountEqual(s.registered_names(), ["a:1", "b:2"])

    def test_thread_concurrent_registration(self):
        """多线程各自注册不同服务名，全部成功且互不干扰。"""
        s = ServiceRegistry()
        n = 50
        errors = []
        barrier = threading.Barrier(n)

        def worker(i: int):
            try:
                barrier.wait()  # 尽量让线程同时进入 register
                s.register(f"demo:{i}", i)
            except Exception as exc:  # 捕获并记录，供主线程断言
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(s.registered_names()), n)
        for i in range(n):
            self.assertEqual(s.get(f"demo:{i}"), i)


if __name__ == "__main__":
    unittest.main()