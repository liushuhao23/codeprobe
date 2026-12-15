from unittest import TestCase

from langchain_core.exceptions import OutputParserException
from langchain_core.runnables import RunnableLambda

from app.interview.interviewGraph import buildQuestionChain


class QuestionContractTests(TestCase):
    def testAcceptsValidOutput(self):
        chain = buildQuestionChain(RunnableLambda(lambda _: '{"text":"请介绍项目。"}'))
        self.assertEqual(chain.invoke({}).text, "请介绍项目。")

    def testRejectsMissingOrInvalidField(self):
        for modelOutput in ('{}', '{"text":42}', '{"text":"  "}', '{"text":"问题","extra":1}'):
            with self.subTest(modelOutput=modelOutput):
                chain = buildQuestionChain(RunnableLambda(lambda _: modelOutput))
                with self.assertRaises(OutputParserException):
                    chain.invoke({})
