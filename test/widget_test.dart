// This is a basic Flutter widget test.
//
// To perform an interaction with a widget in your test, use the WidgetTester
// utility in the flutter_test package. For example, you can send tap and scroll
// gestures. You can also use WidgetTester to find child widgets in the widget
// tree, read text, and verify that the values of widget properties are correct.

import 'package:flutter_test/flutter_test.dart';
import 'package:academy_text_generator/main.dart';

void main() {
  testWidgets('앱이 뜨고 주요 버튼이 보인다', (WidgetTester tester) async {
    await tester.pumpWidget(const AcademyTextGeneratorApp());

    expect(find.text('학습 안내문 생성기'), findsOneWidget); // AppBar 제목
    expect(find.text('문자 생성'), findsOneWidget);
  });
}
