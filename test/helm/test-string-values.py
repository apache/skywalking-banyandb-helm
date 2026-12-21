#!/usr/bin/env python3
# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements.  See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License.  You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Env, toleration, nodeSelector and affinity values render as strings; requires helm and Python PyYAML.

Kubernetes types all of them as strings, and both the API server and server-side apply reject a boolean or a
number there. A value such as "true" or "3" must therefore stay quoted in the rendered manifest.

Run from any directory: python3 test/helm/test-string-values.py
No cluster or network access is needed.
"""

from pathlib import Path
import subprocess
import unittest

import yaml


CHART = Path(__file__).resolve().parents[2] / "chart"
ENV = [
    {"name": "TEST_BOOL", "value": "true"},
    {"name": "TEST_NUMBER", "value": "3"},
    {"name": "TEST_INT", "value": 7},
]
EXPECTED_ENV = {"TEST_BOOL": "true", "TEST_NUMBER": "3", "TEST_INT": "7"}
TOLERATIONS = [
    {"key": "dedicated", "operator": "Equal", "value": "true", "effect": "NoSchedule"},
    {"key": "tier", "operator": "Equal", "value": "3", "effect": "NoSchedule"},
    {"key": "count", "operator": "Equal", "value": 7, "effect": "NoSchedule"},
    {"key": "anything", "operator": "Exists", "effect": "NoSchedule"},
]
NODE_SELECTOR = [
    {"key": "dedicated", "value": "true"},
    {"key": "tier", "value": "3"},
    {"key": "count", "value": 7},
]
EXPECTED_NODE_SELECTOR = {"dedicated": "true", "tier": "3", "count": "7"}
SCHEDULING = {"tolerations": TOLERATIONS, "nodeSelector": NODE_SELECTOR}
STANDALONE_AFFINITY = {
    "nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [
        {"matchExpressions": [{"key": "dedicated", "operator": "In", "values": ["true", "3", 7]}]},
    ]}},
    "podAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [{
        "topologyKey": "kubernetes.io/hostname",
        "namespaces": ["123", 456],
        "labelSelector": {"matchLabels": [{"key": "enabled", "value": "true"}, {"key": "tier", "value": 3}]},
    }]},
}


def render(values):
    values = {"image": {"tag": "render-test"}, "fullnameOverride": "values-test", **values}
    result = subprocess.run(
        ["helm", "template", "values-test", str(CHART), "--values", "-"],
        input=yaml.safe_dump(values), text=True, capture_output=True, check=False,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return [resource for resource in yaml.safe_load_all(result.stdout) if resource]


def workloads(resources):
    return {
        item["metadata"]["name"]: item["spec"]["template"]["spec"]
        for item in resources
        if item["kind"] in ("Deployment", "StatefulSet")
    }


def containers(pod):
    return (pod.get("initContainers") or []) + (pod.get("containers") or [])


def container(pod, name):
    return next(item for item in containers(pod) if item["name"] == name)


class StringValuesRenderTest(unittest.TestCase):
    def assert_all_strings(self, resources):
        for workload, pod in workloads(resources).items():
            for item in containers(pod):
                for env in item.get("env") or []:
                    if "value" in env:
                        with self.subTest(workload=workload, container=item["name"], env=env["name"]):
                            self.assertIsInstance(env["value"], (str, type(None)))
            for toleration in pod.get("tolerations") or []:
                with self.subTest(workload=workload, toleration=toleration.get("key")):
                    self.assertIsInstance(toleration.get("value"), (str, type(None)))
            for key, value in (pod.get("nodeSelector") or {}).items():
                with self.subTest(workload=workload, nodeSelector=key):
                    self.assertIsInstance(value, str)

    def assert_env(self, pod, name):
        rendered = {env["name"]: env.get("value") for env in container(pod, name).get("env") or []}
        for key, value in EXPECTED_ENV.items():
            self.assertEqual(rendered.get(key), value, f"{name}: {key}")

    def assert_tolerations(self, pod):
        rendered = {item["key"]: item.get("value") for item in pod["tolerations"]}
        self.assertEqual(rendered["dedicated"], "true")
        self.assertEqual(rendered["tier"], "3")
        self.assertEqual(rendered["count"], "7")
        self.assertIn(rendered["anything"], (None, ""))

    def assert_scheduling(self, pod):
        self.assert_tolerations(pod)
        self.assertEqual(pod["nodeSelector"], EXPECTED_NODE_SELECTOR)

    def test_cluster(self):
        resources = render({
            "cluster": {
                "liaison": {"env": ENV, **SCHEDULING},
                "data": {"nodeTemplate": {"env": ENV, **SCHEDULING}},
                "fodc": {"agent": {"env": ENV}, "proxy": SCHEDULING},
                "ui": {"type": "Standalone", "standalone": {"env": ENV, **SCHEDULING}},
            },
        })
        self.assert_all_strings(resources)
        pods = workloads(resources)
        liaison = pods["values-test-liaison"]
        self.assert_env(liaison, "liaison")
        self.assert_env(liaison, "fodc-agent")
        self.assert_scheduling(liaison)
        hot = pods["values-test-data-hot"]
        self.assert_env(hot, "data")
        self.assert_env(hot, "fodc-agent")
        self.assert_scheduling(hot)
        self.assert_scheduling(pods["values-test-fodc-proxy"])
        ui = pods["values-test-ui"]
        self.assert_env(ui, "ui")
        self.assert_scheduling(ui)

    def test_standalone(self):
        resources = render({
            "standalone": {"enabled": True, "env": ENV, **SCHEDULING, "affinity": STANDALONE_AFFINITY},
            "cluster": {"enabled": False},
        })
        self.assert_all_strings(resources)
        pod = workloads(resources)["values-test"]
        self.assert_env(pod, "standalone")
        self.assert_scheduling(pod)
        affinity = pod["affinity"]
        terms = affinity["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]["nodeSelectorTerms"]
        self.assertEqual(terms[0]["matchExpressions"][0]["values"], ["true", "3", "7"])
        term = affinity["podAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]
        self.assertEqual(term["namespaces"], ["123", "456"])
        self.assertEqual(term["labelSelector"]["matchLabels"], {"enabled": "true", "tier": "3"})

    def test_standalone_fodc_agent(self):
        # The standalone pod runs the FODC agent only while cluster.enabled and cluster.fodc.enabled are on.
        resources = render({
            "standalone": {"enabled": True},
            "cluster": {"fodc": {"agent": {"env": ENV}}},
        })
        self.assert_all_strings(resources)
        self.assert_env(workloads(resources)["values-test"], "fodc-agent")


if __name__ == "__main__":
    unittest.main(verbosity=2)
